"""Tests for proxima_agent.mcp_server.link."""
import hashlib
import json
import os
import socket
import ssl
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from cryptography import x509

from proxima_agent.mcp_server.link import LinkError, acme, natpmp, netinfo, upnp
from proxima_agent.mcp_server.link.manager import LinkManager, _acme_kind_to_code, retry_delay


class TestAcmeHelpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_b64u_has_no_padding(self):
        self.assertEqual(acme.b64u(b"\xff\xfe"), "__4")

    def test_account_key_is_created_once_and_reused(self):
        path = os.path.join(self.tmp, "account.key")
        k1 = acme.load_or_create_key(path)
        k2 = acme.load_or_create_key(path)
        self.assertEqual(k1.public_key().public_numbers(), k2.public_key().public_numbers())

    def test_jwk_thumbprint_matches_rfc7638_form(self):
        client = acme.AcmeClient("https://example.invalid/dir", os.path.join(self.tmp, "a.key"))
        jwk = client.jwk()
        self.assertEqual(set(jwk), {"crv", "kty", "x", "y"})
        expected = acme.b64u(hashlib.sha256(
            json.dumps(jwk, sort_keys=True, separators=(",", ":")).encode()).digest())
        self.assertEqual(client.thumbprint(), expected)

    def test_challenge_certificate_carries_ip_and_acme_identifier(self):
        cert, _key = acme.challenge_certificate("203.0.113.7", "token.thumb")
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual([str(ip) for ip in san.get_values_for_type(x509.IPAddress)], ["203.0.113.7"])
        ext = cert.extensions.get_extension_for_oid(acme._ACME_IDENTIFIER_OID)
        self.assertTrue(ext.critical)
        self.assertEqual(ext.value.value, b"\x04\x20" + hashlib.sha256(b"token.thumb").digest())

    def test_problem_documents_become_acme_errors(self):
        client = acme.AcmeClient("https://example.invalid/dir", os.path.join(self.tmp, "a.key"))
        client._dir = {"newNonce": "https://example.invalid/nonce", "newAccount": "https://example.invalid/acct"}
        headers = {"Replay-Nonce": "n1"}
        problem = json.dumps({"type": "urn:ietf:params:acme:error:rateLimited", "detail": "slow down"}).encode()
        with patch.object(client, "_http", side_effect=[(200, headers, b""), (429, headers, problem)]):
            with self.assertRaises(acme.AcmeError) as ctx:
                client.register()
        self.assertEqual(ctx.exception.kind, "rateLimited")
        self.assertEqual(_acme_kind_to_code(ctx.exception.kind), "too_many_attempts")

    def test_bad_nonce_is_retried_once(self):
        client = acme.AcmeClient("https://example.invalid/dir", os.path.join(self.tmp, "a.key"))
        client._dir = {"newNonce": "https://example.invalid/nonce", "newAccount": "https://example.invalid/acct"}
        bad = json.dumps({"type": "urn:ietf:params:acme:error:badNonce"}).encode()
        replies = [
            (200, {"Replay-Nonce": "n1"}, b""),
            (400, {"Replay-Nonce": "n2"}, bad),
            (201, {"Replay-Nonce": "n3", "Location": "https://example.invalid/acct/1"}, b"{}"),
        ]
        with patch.object(client, "_http", side_effect=replies):
            client.register()
        self.assertEqual(client.kid, "https://example.invalid/acct/1")


class TestErrorCodes(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(_acme_kind_to_code("connection"), "not_reachable")
        self.assertEqual(_acme_kind_to_code("unauthorized"), "not_reachable")
        self.assertEqual(_acme_kind_to_code("network"), "no_internet")
        self.assertEqual(_acme_kind_to_code("rejectedIdentifier"), "certificate_failed")


class TestUpnp(unittest.TestCase):
    def gateway(self):
        return upnp.Gateway("http://192.168.1.1:5000/ctl", "urn:schemas-upnp-org:service:WANIPConnection:1",
                            "192.168.1.20")

    def test_soap_value_reads_namespaced_tags(self):
        xml = "<s:Body><u:R><NewExternalIPAddress>203.0.113.9</NewExternalIPAddress></u:R></s:Body>"
        self.assertEqual(upnp._soap_value(xml, "NewExternalIPAddress"), "203.0.113.9")
        self.assertIsNone(upnp._soap_value(xml, "Missing"))

    def test_add_falls_back_to_permanent_lease(self):
        gw = self.gateway()
        calls = []

        def fake_call(action, args, timeout=6.0):
            calls.append((action, args.get("NewLeaseDuration")))
            if action == "GetSpecificPortMappingEntry":
                raise upnp.UpnpError("714 NoSuchEntryInArray")
            if action == "AddPortMapping" and args["NewLeaseDuration"] != 0:
                raise upnp.UpnpError("AddPortMapping failed: 725 OnlyPermanentLeasesSupported")
            return "<ok/>"

        with patch.object(gw, "_call", side_effect=fake_call):
            self.assertEqual(gw.add(443, 50000, "Proxima Agent", 3600), 443)
        self.assertEqual([c for c in calls if c[0] == "AddPortMapping"], [("AddPortMapping", 3600), ("AddPortMapping", 0)])

    def test_add_refuses_port_used_by_another_device(self):
        gw = self.gateway()
        xml = "<NewInternalClient>192.168.1.99</NewInternalClient><NewInternalPort>443</NewInternalPort>"
        with patch.object(gw, "_call", return_value=xml):
            with self.assertRaises(upnp.UpnpError):
                gw.add(443, 50000, "Proxima Agent")


class _FakeUdp:
    """Answers NAT-PMP requests like a router at 192.168.1.1."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def settimeout(self, t):
        pass

    def sendto(self, data, addr):
        self.sent.append((data, addr))

    def recvfrom(self, n):
        if not self.replies:
            import socket as _s
            raise _s.timeout()
        return self.replies.pop(0), ("192.168.1.1", 5351)


class TestNatPmp(unittest.TestCase):
    def test_external_ip_and_mapping(self):
        import struct
        ext_reply = struct.pack("!BBHI", 0, 128, 0, 1) + bytes([93, 184, 216, 5])
        map_reply = struct.pack("!BBHIHHI", 0, 130, 0, 2, 50000, 50443, 3600)
        fake = _FakeUdp([ext_reply, map_reply])
        with patch("socket.socket", return_value=fake):
            gw = natpmp.NatPmpGateway("192.168.1.1", "192.168.1.20")
            self.assertEqual(gw.external_ip(), "93.184.216.5")
            self.assertEqual(gw.add(443, 50000, "Proxima Agent", 3600), 50443)
        self.assertEqual(fake.sent[1][0], struct.pack("!BBHHHI", 0, 2, 0, 50000, 443, 3600))

    def test_error_result_raises(self):
        import struct
        fake = _FakeUdp([struct.pack("!BBHIHHI", 0, 130, 3, 0, 0, 0, 0)])
        with patch("socket.socket", return_value=fake):
            with self.assertRaises(natpmp.NatPmpError):
                natpmp.NatPmpGateway("192.168.1.1", "192.168.1.20").add(443, 50000)

    def test_no_answer_means_no_gateway(self):
        with patch("socket.socket", return_value=_FakeUdp([])):
            self.assertIsNone(natpmp.discover("192.168.1.1", "192.168.1.20"))
        self.assertIsNone(natpmp.discover(None, "192.168.1.20"))


class TestRecovery(unittest.TestCase):
    def test_retry_delay_grows_and_caps(self):
        self.assertEqual(retry_delay("no_internet", 0), 30)
        self.assertEqual(retry_delay("no_internet", 1), 60)
        self.assertEqual(retry_delay("no_internet", 99), 600)
        self.assertEqual(retry_delay("too_many_attempts", 0), 3600)
        self.assertGreaterEqual(retry_delay("not_reachable", 0), 900)
        self.assertEqual(retry_delay("something_new", 0), retry_delay("unexpected", 0))

    def test_wait_wakes_on_network_change(self):
        import time as _time
        from proxima_agent.mcp_server.link import manager as manager_mod
        mgr = LinkManager(tempfile.mkdtemp(), lambda e: None)
        ips = iter(["192.168.1.20", "10.0.0.5"])
        with patch.object(manager_mod, "_WATCH_EVERY", 0.05), \
             patch.object(netinfo, "local_ipv4", side_effect=lambda: next(ips, "10.0.0.5")):
            started = _time.monotonic()
            mgr._wait(30)
        self.assertLess(_time.monotonic() - started, 5)

    def test_wait_wakes_on_try_again(self):
        import threading
        import time as _time
        mgr = LinkManager(tempfile.mkdtemp(), lambda e: None)
        threading.Timer(0.1, mgr.retry_now).start()
        started = _time.monotonic()
        with patch.object(netinfo, "local_ipv4", return_value="192.168.1.20"):
            mgr._wait(30)
        self.assertLess(_time.monotonic() - started, 5)

    def test_run_forever_reports_retry_time_and_stops(self):
        import threading
        events = []
        mgr = LinkManager(tempfile.mkdtemp(), events.append)
        with patch.object(mgr, "_connect_and_hold", side_effect=LinkError("no_internet", "offline")), \
             patch.object(netinfo, "local_ipv4", return_value="192.168.1.20"):
            t = threading.Thread(target=mgr.run_forever)
            t.start()
            for _ in range(100):
                if events:
                    break
                threading.Event().wait(0.02)
            mgr.close()
            t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(events[0]["error_code"], "no_internet")
        self.assertEqual(events[0]["retry_in"], 30)


class TestNetinfo(unittest.TestCase):
    def test_public_ipv4_rules(self):
        self.assertTrue(netinfo.is_public_ipv4("8.8.8.8"))
        for value in ("10.0.0.5", "192.168.1.2", "100.64.3.4", "127.0.0.1", "not-an-ip"):
            with self.subTest(value=value):
                self.assertFalse(netinfo.is_public_ipv4(value))

    def test_host_for_url_brackets_ipv6(self):
        self.assertEqual(netinfo.host_for_url("2001:db8::1"), "[2001:db8::1]")
        self.assertEqual(netinfo.host_for_url("203.0.113.1"), "203.0.113.1")


class TestChallengeResponders(unittest.TestCase):
    def test_http_responder_serves_only_known_tokens(self):
        import urllib.error
        import urllib.request
        from proxima_agent.mcp_server.link.challenge import HttpResponder
        from proxima_agent.mcp_server.link.manager import _free_port

        responder = HttpResponder(_free_port())
        try:
            responder.tokens["abc"] = "abc.thumb"
            base = f"http://127.0.0.1:{responder.port}/.well-known/acme-challenge/"
            with urllib.request.urlopen(base + "abc", timeout=5) as resp:
                self.assertEqual(resp.read(), b"abc.thumb")
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "other", timeout=5)
        finally:
            responder.close()

    def test_tls_alpn_switch_answers_only_the_ca_check(self):
        import asyncio

        mgr = LinkManager(tempfile.mkdtemp(), lambda e: None)
        mgr.alpn.set("198.51.100.7", "tok.thumb")

        async def run():
            server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0, ssl=mgr.ssl_context)
            port = server.sockets[0].getsockname()[1]

            async def fetch(sni, alpn):
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                ctx.set_alpn_protocols(alpn)
                _, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx, server_hostname=sni)
                sslobj = writer.get_extra_info("ssl_object")
                cert = x509.load_der_x509_certificate(sslobj.getpeercert(binary_form=True))
                chosen = sslobj.selected_alpn_protocol()
                writer.close()
                return chosen, any(e.oid == acme._ACME_IDENTIFIER_OID for e in cert.extensions)

            try:
                return (await fetch("7.100.51.198.in-addr.arpa", ["acme-tls/1"]),
                        await fetch(None, ["http/1.1"]))
            finally:
                server.close()

        ca_check, normal = asyncio.run(run())
        self.assertEqual(ca_check, ("acme-tls/1", True))
        self.assertEqual(normal, ("http/1.1", False))


class TestLinkManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.events = []
        self.mgr = LinkManager(self.tmp, self.events.append, acme_directory="https://example.invalid/dir")

    def test_starts_with_a_working_tls_context(self):
        self.assertIsInstance(self.mgr.ssl_context, ssl.SSLContext)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "remote", "cert.pem")))

    def test_secret_and_port_persist(self):
        secret, port = self.mgr.secret, self.mgr.local_port
        again = LinkManager(self.tmp, self.events.append)
        self.assertEqual(again.secret, secret)
        self.assertEqual(again.local_port, port)

    def test_direct_address_only_when_certificate_matches(self):
        self.mgr.state.update({"ip": "93.184.216.5", "external_port": 443})
        self.assertIsNone(self.mgr._direct_base())
        self.mgr.state["cert_ip"] = "93.184.216.5"
        self.assertEqual(self.mgr._direct_base(), "https://93.184.216.5")
        self.mgr.state["external_port"] = 8443
        self.assertEqual(self.mgr._direct_base(), "https://93.184.216.5:8443")

    def test_url_follows_the_active_link(self):
        self.assertIsNone(self.mgr.url())
        self.mgr.base = "https://a-b.trycloudflare.com"
        self.assertEqual(self.mgr.url(), f"https://a-b.trycloudflare.com/mcp/{self.mgr.secret}")

    def test_regenerate_without_a_link_announces_nothing(self):
        before = self.mgr.secret
        self.mgr.regenerate()
        self.assertNotEqual(self.mgr.secret, before)
        self.assertEqual(self.events, [])

    def test_regenerate_changes_secret_and_announces(self):
        self.mgr.base = "https://a-b.trycloudflare.com"
        before = self.mgr.secret
        self.mgr.regenerate()
        self.assertNotEqual(self.mgr.secret, before)
        self.assertEqual(self.events[-1]["reason"], "regenerated")

    def test_delete_removes_link_files(self):
        _ = self.mgr.secret
        self.mgr.delete()
        remote = os.path.join(self.tmp, "remote")
        self.assertFalse(os.path.exists(os.path.join(remote, "link.json")))
        self.assertFalse(os.path.exists(os.path.join(remote, "cert.pem")))

    def test_shared_connection_is_reported(self):
        gw = MagicMock()
        gw.external_ip.return_value = "100.70.1.2"
        with patch.object(netinfo, "public_ipv4", return_value="93.184.216.5"), \
             patch.object(netinfo, "local_ipv4", return_value="192.168.1.20"), \
             patch.object(netinfo, "stable_public_ipv6", return_value=None), \
             patch.object(upnp, "discover", return_value=gw):
            with self.assertRaises(LinkError) as ctx:
                self.mgr._prepare_direct()
        self.assertEqual(ctx.exception.code, "shared_connection")

    def test_no_router_support_is_reported(self):
        with patch.object(netinfo, "public_ipv4", return_value="93.184.216.5"), \
             patch.object(netinfo, "local_ipv4", return_value="192.168.1.20"), \
             patch.object(netinfo, "stable_public_ipv6", return_value=None), \
             patch.object(upnp, "discover", return_value=None), \
             patch.object(netinfo, "default_gateway", return_value="192.168.1.1"), \
             patch.object(natpmp, "discover", return_value=None):
            with self.assertRaises(LinkError) as ctx:
                self.mgr._prepare_direct()
        self.assertEqual(ctx.exception.code, "router_blocked")

    def test_prepare_maps_port_and_reuses_valid_certificate(self):
        gw = MagicMock()
        gw.external_ip.return_value = "93.184.216.5"
        gw.add.return_value = 443
        self.mgr.state.update({"cert_ip": "93.184.216.5", "cert_expires": "2999-01-01T00:00:00+00:00"})
        with patch.object(netinfo, "public_ipv4", return_value="93.184.216.5"), \
             patch.object(netinfo, "local_ipv4", return_value="192.168.1.20"), \
             patch.object(upnp, "discover", return_value=gw), \
             patch.object(self.mgr, "_issue") as issue:
            self.mgr._prepare_direct()
        issue.assert_not_called()
        gw.add.assert_called_once()
        self.assertEqual(gw.add.call_args[0][0], 443)
        self.assertEqual(self.mgr._direct_base(), "https://93.184.216.5")

    def test_new_certificate_follows_address_change(self):
        gw = MagicMock()
        self.mgr.state.update({"ip": "93.184.216.5", "cert_ip": "93.184.216.5", "external_port": 443,
                               "cert_expires": "2999-01-01T00:00:00+00:00"})
        gw.external_ip.return_value = "93.184.216.99"
        gw.add.return_value = 443

        def fake_issue():
            self.mgr.state.update({"cert_ip": "93.184.216.99", "cert_expires": "2999-01-01T00:00:00+00:00"})

        with patch.object(netinfo, "public_ipv4", return_value="93.184.216.99"), \
             patch.object(netinfo, "local_ipv4", return_value="192.168.1.20"), \
             patch.object(upnp, "discover", return_value=gw), \
             patch.object(self.mgr, "_issue", side_effect=fake_issue) as issue:
            self.mgr._prepare_direct()
        issue.assert_called_once()
        self.assertEqual(self.mgr._direct_base(), "https://93.184.216.99")

    def test_changed_link_after_restart_is_announced(self):
        self.mgr.base = "https://one.trycloudflare.com"
        self.mgr._announce("ready")
        self.assertNotIn("reason", self.events[-1])
        again = LinkManager(self.tmp, self.events.append)
        again.base = "https://two.trycloudflare.com"
        again._announce("ready")
        self.assertEqual(self.events[-1]["reason"], "address_changed")
        again._announce("ready")
        self.assertNotIn("reason", self.events[-1])


class _FakeLink:
    name = "fake"
    probe = False

    def __init__(self, base, life=2):
        self.base = base
        self.changed = threading.Event()
        self.closed = False
        self._checks = life

    def broken(self):
        self._checks -= 1
        return "gone" if self._checks < 0 else None

    def close(self):
        self.closed = True


class TestLinkChain(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.mgr = LinkManager(tempfile.mkdtemp(), self.events.append)
        self.mgr.http_port = 1

    def _fail(self, code="link_unavailable"):
        def opener():
            raise LinkError(code, "nope")
        return opener

    def test_falls_back_to_the_next_link_and_holds_it(self):
        link = _FakeLink("https://abc.lhr.life")
        providers = (("cloudflare", self._fail()), ("localhost_run", lambda: link), ("direct", self._fail()))
        with patch.object(self.mgr, "_providers", return_value=providers), \
             patch.object(link.changed, "wait", return_value=False):
            self.mgr._connect_and_hold()
        ready = [e for e in self.events if e.get("state") == "ready"]
        self.assertEqual(ready[0]["url"], f"https://abc.lhr.life/mcp/{self.mgr.secret}")
        self.assertTrue(link.closed)
        self.assertIsNone(self.mgr.base)

    def test_rotated_address_is_announced(self):
        link = _FakeLink("https://abc.lhr.life", life=3)
        original = link.broken

        def broken():
            link.base = "https://xyz.lhr.life"
            return original()

        link.broken = broken
        with patch.object(self.mgr, "_providers", return_value=(("x", lambda: link),)), \
             patch.object(link.changed, "wait", return_value=False):
            self.mgr._connect_and_hold()
        ready = [e for e in self.events if e.get("state") == "ready"]
        self.assertEqual(ready[-1]["reason"], "address_changed")
        self.assertIn("xyz.lhr.life", ready[-1]["url"])

    def test_all_links_failing_reports_one_plain_problem(self):
        providers = (("cloudflare", self._fail()), ("direct", self._fail("router_blocked")))
        with patch.object(self.mgr, "_providers", return_value=providers), \
             patch.object(netinfo, "public_ipv4", return_value="93.184.216.5"):
            with self.assertRaises(LinkError) as ctx:
                self.mgr._connect_and_hold()
        self.assertEqual(ctx.exception.code, "link_unavailable")
        with patch.object(self.mgr, "_providers", return_value=providers), \
             patch.object(netinfo, "public_ipv4", return_value=None):
            with self.assertRaises(LinkError) as ctx:
                self.mgr._connect_and_hold()
        self.assertEqual(ctx.exception.code, "no_internet")

    def test_failed_direct_link_waits_before_trying_again(self):
        with patch.object(self.mgr, "_prepare_direct", side_effect=LinkError("router_blocked", "x")) as prep:
            with self.assertRaises(LinkError):
                self.mgr._open_direct()
            self.assertIsNone(self.mgr._open_direct())
        prep.assert_called_once()

    def test_dropped_link_reconnects_without_an_error(self):
        calls = []

        def connect():
            calls.append(1)
            if len(calls) >= 2:
                self.mgr._stop.set()
            return 500.0

        with patch.object(self.mgr, "_connect_and_hold", side_effect=connect), \
             patch.object(netinfo, "local_ipv4", return_value="192.168.1.20"):
            self.mgr.run_forever()
        self.assertEqual(len(calls), 2)
        self.assertFalse(any(e.get("state") == "error" for e in self.events))
        self.assertEqual(self.events[0]["reason"], "reconnecting")


def _script_tunnel(lines, cls=None, linger=30):
    from proxima_agent.mcp_server.link.tunnels import CloudflareTunnel

    code = "import sys,time\n" + "".join(f"print({line!r}, flush=True)\n" for line in lines) + f"time.sleep({linger})\n"

    class Scripted(cls or CloudflareTunnel):
        def command(self):
            return [sys.executable, "-c", code]

    return Scripted("unused", 1, os.path.join(tempfile.mkdtemp(), "c.yml"))


class TestTunnels(unittest.TestCase):
    def test_cloudflare_lines_give_address_and_health(self):
        t = _script_tunnel([])
        t.on_line("INF |  https://filename-assists-thin.trycloudflare.com    |")
        t.on_line("INF Requesting new quick Tunnel on trycloudflare.com... https://api.trycloudflare.com")
        self.assertEqual(t.base, "https://filename-assists-thin.trycloudflare.com")
        self.assertFalse(t.up)
        t.on_line("INF Registered tunnel connection connIndex=0 location=del02 protocol=quic")
        self.assertTrue(t.up)
        t.on_line("ERR Unregistered tunnel connection connIndex=0")
        self.assertFalse(t.up)
        self.assertIsNotNone(t.down_since)
        t.on_line("INF Registered tunnel connection connIndex=0")
        self.assertIsNone(t.down_since)
        t.on_line("ERR failed to request quick Tunnel: 429 Too Many Requests")
        self.assertIn("429", t.fatal)

    def test_localhost_run_json_events(self):
        from proxima_agent.mcp_server.link.tunnels import LocalhostRunTunnel

        t = LocalhostRunTunnel("ssh", 1, tempfile.mkdtemp())
        t.on_line("Welcome to localhost.run!")
        t.on_line("If you get a permission denied error check the faq for how to connect with a key or")
        self.assertIsNone(t.fatal)
        t.on_line('{"type":"run.localhost.tunnel.notice","data":{"message":"slow"}}')
        self.assertIsNone(t.base)
        t.on_line('{"type":"run.localhost.tunnel.registered","data":{"address":"fe79fd56526f98.app.lhr.life"}}')
        self.assertEqual(t.base, "https://fe79fd56526f98.app.lhr.life")
        self.assertTrue(t.up)
        t.on_line('{"type":"run.localhost.tunnel.registered","data":{"address":"bad host/x"}}')
        self.assertEqual(t.base, "https://fe79fd56526f98.app.lhr.life")
        t.on_line("nokey@localhost.run: Permission denied (publickey).")
        self.assertIn("Permission denied", t.fatal)
        command = t.command()
        self.assertIn("nokey@localhost.run", command)
        self.assertIn("BatchMode=yes", command)

    def test_real_process_start_health_and_close(self):
        t = _script_tunnel(["INF |  https://a-b-c.trycloudflare.com  |", "INF Registered tunnel connection connIndex=0"])
        self.assertEqual(t.start(timeout=20), "https://a-b-c.trycloudflare.com")
        self.assertIsNone(t.broken())
        t.close()
        self.assertIsNotNone(t.proc.poll())
        self.assertEqual(t.broken(), "closed")

    def test_refused_tunnel_fails_fast(self):
        t = _script_tunnel(["ERR failed to request quick Tunnel: 500"])
        with self.assertRaises(LinkError) as ctx:
            t.start(timeout=20)
        self.assertEqual(ctx.exception.code, "link_unavailable")
        self.assertIsNotNone(t.proc.poll())

    def test_program_that_exits_is_reported(self):
        t = _script_tunnel(["nothing useful"], linger=0)
        with self.assertRaises(LinkError) as ctx:
            t.start(timeout=20)
        self.assertIn("stopped", ctx.exception.detail)

    def test_process_that_dies_later_is_broken(self):
        t = _script_tunnel(["INF |  https://a-b-c.trycloudflare.com  |", "INF Registered tunnel connection"], linger=1)
        t.start(timeout=20)
        t.proc.wait(20)
        self.assertIn("stopped", t.broken())
        t.close()


class TestBinaries(unittest.TestCase):
    def test_asset_names(self):
        from proxima_agent.mcp_server.link.binaries import cloudflared_asset

        self.assertEqual(cloudflared_asset("Windows", "AMD64"), "cloudflared-windows-amd64.exe")
        self.assertEqual(cloudflared_asset("Windows", "ARM64"), "cloudflared-windows-amd64.exe")
        self.assertEqual(cloudflared_asset("Darwin", "arm64"), "cloudflared-darwin-arm64.tgz")
        self.assertEqual(cloudflared_asset("Linux", "aarch64"), "cloudflared-linux-arm64")
        self.assertIsNone(cloudflared_asset("SunOS", "sparc"))

    def test_program_already_on_the_computer_is_used(self):
        from proxima_agent.mcp_server.link import binaries

        with patch.object(binaries.shutil, "which", return_value="/usr/bin/cloudflared"), \
             patch.object(binaries, "_works", return_value=True), \
             patch.object(binaries, "_download") as download:
            self.assertEqual(binaries.find_cloudflared(tempfile.mkdtemp()), "/usr/bin/cloudflared")
        download.assert_not_called()

    def test_download_with_wrong_checksum_is_rejected(self):
        from proxima_agent.mcp_server.link import binaries

        target = os.path.join(tempfile.mkdtemp(), "cloudflared.exe")
        with patch.object(binaries, "_release_info", return_value=("https://example.invalid/x", "00" * 32)), \
             patch.object(binaries, "_get", return_value=b"not the real file"):
            with self.assertRaises(LinkError):
                binaries._download(target, "cloudflared-windows-amd64.exe")
        self.assertFalse(os.path.exists(target))

    def test_old_copy_is_kept_when_refresh_fails(self):
        from proxima_agent.mcp_server.link import binaries

        bin_dir = tempfile.mkdtemp()
        target = os.path.join(bin_dir, "cloudflared.exe" if os.name == "nt" else "cloudflared")
        with open(target, "wb") as f:
            f.write(b"x")
        old = 1_000_000
        os.utime(target, (old, old))
        with patch.object(binaries.shutil, "which", return_value=None), \
             patch.object(binaries, "_works", return_value=True), \
             patch.object(binaries, "_download", side_effect=LinkError("no_internet", "offline")):
            self.assertEqual(binaries.find_cloudflared(bin_dir), target)
        self.assertGreater(os.path.getmtime(target), old)


class TestForwarder(unittest.TestCase):
    def test_https_is_passed_to_the_local_server(self):
        import http.server
        from proxima_agent.mcp_server.link.forwarder import TlsForwarder

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = b"agent:" + self.path.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        backend = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=backend.serve_forever, daemon=True).start()
        mgr = LinkManager(tempfile.mkdtemp(), lambda e: None)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        sock.setblocking(False)
        port = sock.getsockname()[1]
        fwd = TlsForwarder([sock], mgr.ssl_context, backend.server_address[1])
        try:
            self.assertTrue(fwd.start())
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            with socket.create_connection(("127.0.0.1", port), timeout=10) as raw, \
                    ctx.wrap_socket(raw) as tls:
                tls.sendall(b"GET /mcp/abc HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
                data = b""
                while True:
                    chunk = tls.recv(4096)
                    if not chunk:
                        break
                    data += chunk
            self.assertIn(b"200", data.split(b"\r\n")[0])
            self.assertTrue(data.endswith(b"agent:/mcp/abc"))
        finally:
            fwd.close()
            backend.shutdown()


if __name__ == "__main__":
    unittest.main()
