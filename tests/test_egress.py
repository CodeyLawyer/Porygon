import asyncio
import json
import logging
import socket

import httpx
import pytest

import server


@pytest.fixture(autouse=True)
def resolve_check_on(monkeypatch):
    monkeypatch.setenv("RESOLVE_CHECK", "1")
    server._PUBLIC_HOSTS.clear()
    yield
    server._PUBLIC_HOSTS.clear()


def answer(*ips):
    def fake(host, port, *args, **kwargs):
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]
    return fake


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.9", "169.254.169.254", "0.0.0.0",
                                "::1", "fe80::1", "fd00::1", "::ffff:10.0.0.1", "100.64.0.1"])
def test_a_host_that_resolves_to_a_non_public_address_is_refused(monkeypatch, ip):
    monkeypatch.setattr(socket, "getaddrinfo", answer(ip))
    with pytest.raises(server.UrlNotAllowed, match="non-public"):
        asyncio.run(server.assert_public_host("www.elcom.admin.ch"))


def test_one_internal_address_among_public_ones_is_enough_to_refuse(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", answer("93.184.216.34", "10.0.0.5"))
    with pytest.raises(server.UrlNotAllowed):
        asyncio.run(server.assert_public_host("www.elcom.admin.ch"))


def test_public_addresses_pass_and_the_answer_is_reused(monkeypatch):
    calls = []

    def counting(host, port, *a, **k):
        calls.append(host)
        return answer("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")(host, port)

    monkeypatch.setattr(socket, "getaddrinfo", counting)

    async def twice():
        await server.assert_public_host("www.elcom.admin.ch")
        await server.assert_public_host("www.elcom.admin.ch")

    asyncio.run(twice())
    assert calls == ["www.elcom.admin.ch"]


def test_a_resolver_failure_is_not_reported_as_a_policy_violation(monkeypatch):
    def failing(*a, **k):
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", failing)
    with pytest.raises(socket.gaierror) as info:
        asyncio.run(server.assert_public_host("www.elcom.admin.ch"))
    assert not isinstance(info.value, server.UrlNotAllowed) and not isinstance(info.value, ValueError)


def test_the_check_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("RESOLVE_CHECK", "0")
    monkeypatch.setattr(socket, "getaddrinfo", answer("10.0.0.5"))
    asyncio.run(server.assert_public_host("www.elcom.admin.ch"))


def test_the_url_policy_error_is_a_value_error_of_its_own_type():
    with pytest.raises(server.UrlNotAllowed) as info:
        server._check_url("http://www.elcom.admin.ch/x")
    assert isinstance(info.value, ValueError)
    with pytest.raises(server.UrlNotAllowed):
        server._check_url("https://evil.example.org/x")


def test_fetch_refuses_before_any_request_when_the_host_is_internal(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", answer("169.254.169.254"))
    sent = []

    class Boom:
        def stream(self, *a, **k):
            sent.append(a)
            raise AssertionError("a request was sent")

    monkeypatch.setattr(server, "_client", lambda: Boom())
    with pytest.raises(server.UrlNotAllowed):
        asyncio.run(server._fetch("https://www.elcom.admin.ch/de/weisungen"))
    assert sent == []


def test_the_live_tools_share_one_client_per_event_loop():
    async def two():
        return server._client(), server._client()

    a, b = asyncio.run(two())
    assert a is b and isinstance(a, httpx.AsyncClient)
    c, _ = asyncio.run(two())
    assert c is not a  # a new loop gets a new client (matters for tests; production has one loop)


def test_json_log_lines_carry_fixed_fields_and_the_exception_type_only():
    fmt = server.JsonFormatter()
    try:
        raise KeyError("secret-looking-detail")
    except KeyError:
        import sys

        rec = logging.LogRecord("porygon", logging.WARNING, __file__, 1, "page %s failed", ("x",), sys.exc_info())
    line = fmt.format(rec)
    data = json.loads(line)
    assert set(data) == {"ts", "level", "logger", "msg", "exc_type"}
    assert data["msg"] == "page x failed" and data["level"] == "WARNING" and data["exc_type"] == "KeyError"
    assert "secret-looking-detail" not in line and "Traceback" not in line
