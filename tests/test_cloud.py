"""End-to-end test of PyKasaCloud against a fake TP-Link cloud.

The fake cloud answers the login, getDeviceList, refreshToken and passthrough methods the
way wap.tplinkcloud.com does, and the passthrough relays to a fake HS220 v1.0 dimmer built
from python-kasa's own device fixture. This exercises every python-kasa internal the
library builds on (IotProtocol, HttpClient, BaseTransport, the retry path), which is what
breaks when python-kasa changes.

Run: python -m unittest discover tests
"""

import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import aiohttp
from kasa import AuthenticationError
from kasa.httpclient import HttpClient
from kasa.iot import IotDimmer

from pykasacloud import KasaCloud

FIXTURE = Path(__file__).parent / "fixtures" / "HS220(US)_1.0_1.5.7.json"
APP_SERVER = "https://use1-wap.tplinkcloud.com"
DEVICE_ID = "8006F1E5D0C3B2A1"


class FakeDimmer:
    """Answers IOT-protocol requests from a python-kasa fixture, applying set_* calls."""

    def __init__(self) -> None:
        self.state = json.loads(FIXTURE.read_text())
        self.calls: list[tuple[str, str, dict]] = []

    def handle(self, request: dict) -> dict:
        response: dict = {}
        for module, methods in request.items():
            known = self.state.get(module)
            response[module] = {}
            for method, params in methods.items():
                self.calls.append((module, method, params))
                if known is None or "err_code" in known and known["err_code"] != 0:
                    response[module] = known or {"err_code": -1, "err_msg": "module not support"}
                    break
                # Writes first: the fixture also holds recorded replies to set_* calls,
                # which would otherwise be replayed without changing any state.
                if method.startswith("set_") or method == "transition_light_state":
                    self._apply(module, method, params)
                    response[module][method] = {"err_code": 0}
                elif method in known:
                    response[module][method] = copy.deepcopy(known[method])
                else:
                    response[module][method] = {"err_code": -2, "err_msg": "member not support"}
        return response

    def _apply(self, module: str, method: str, params: dict) -> None:
        info = self.state["system"]["get_sysinfo"]
        if method == "set_relay_state":
            info["relay_state"] = params["state"]
        elif method == "set_brightness":
            info["brightness"] = params["brightness"]
        elif method == "set_dimmer_transition":  # what python-kasa sends to set brightness
            info["brightness"] = params["brightness"]
            info["relay_state"] = 1
        elif method == "transition_light_state":
            info["relay_state"] = params.get("on_off", info["relay_state"])
            if "brightness" in params:
                info["brightness"] = params["brightness"]


class FakeCloud:
    """Stands in for wap.tplinkcloud.com and the per-region app server."""

    def __init__(self) -> None:
        self.device = FakeDimmer()
        self.token = "token-1"
        self.expire_next_passthrough = False
        self.requests: list[tuple[str, dict]] = []

    async def post(self, url, **kwargs):
        payload = kwargs["json"]  # HttpClient.post is called with json=<payload>
        self.requests.append((str(url), payload))
        method = payload["method"]
        params = payload["params"]
        assert params["appType"]
        if method == "login":
            if params["cloudPassword"] != "secret":
                return 200, {"error_code": -20601, "msg": "Incorrect email or password"}
            return 200, {
                "error_code": 0,
                "result": {"accountId": "4242", "token": self.token, "refreshToken": "refresh-1"},
            }
        if method == "refreshToken":
            assert params["refreshToken"] == "refresh-1"
            self.token = "token-2"
            return 200, {"error_code": 0, "result": {"token": self.token}}
        if params.get("token") != self.token:
            return 200, {"error_code": -20651, "msg": "Token expired"}
        if method == "getDeviceList":
            return 200, {
                "error_code": 0,
                "result": {
                    "deviceList": [
                        {
                            "deviceId": DEVICE_ID,
                            "deviceMac": "AABBCCDDEEFF",
                            "deviceName": "Smart Wi-Fi Dimmer",
                            "deviceModel": "HS220(US)",
                            "alias": "Hall dimmer",
                            "status": 1,
                            "hwId": "HW-ID",
                            "appServerUrl": APP_SERVER,
                        }
                    ]
                },
            }
        if method == "passthrough":
            assert str(url) == APP_SERVER
            assert params["deviceId"] == DEVICE_ID
            if self.expire_next_passthrough:
                self.expire_next_passthrough = False
                return 200, {"error_code": -20651, "msg": "Token expired"}
            answer = self.device.handle(json.loads(params["requestData"]))
            return 200, {"error_code": 0, "result": {"responseData": json.dumps(answer)}}
        return 200, {"error_code": -20103, "msg": "Missing method"}


class CloudTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = FakeCloud()
        fake = self.fake

        async def fake_post(_client, url, **kwargs):
            return await fake.post(url, **kwargs)

        self.patcher = patch.object(HttpClient, "post", new=fake_post)
        self.patcher.start()
        self.session = aiohttp.ClientSession()
        self.saved_tokens: list[dict] = []

        async def on_token(token):
            self.saved_tokens.append(dict(token))

        self.on_token = on_token

    async def asyncTearDown(self) -> None:
        self.patcher.stop()
        await self.session.close()

    async def _login(self) -> KasaCloud:
        return await KasaCloud.kasacloud(
            client_session=self.session,
            username="user@example.com",
            password="secret",
            token_update_callback=self.on_token,
        )

    async def test_bad_password(self) -> None:
        with self.assertRaises(AuthenticationError):
            await KasaCloud.kasacloud(
                client_session=self.session, username="user@example.com", password="wrong"
            )

    async def test_login_list_and_dimmer(self) -> None:
        cloud = await self._login()
        self.assertEqual(cloud.token["token"], "token-1")
        self.assertEqual(cloud.token["account_id"], "4242")
        self.assertEqual(self.saved_tokens[-1]["refresh_token"], "refresh-1")

        devices = await cloud.get_device_list()
        self.assertEqual([d["alias"] for d in devices], ["Hall dimmer"])

        device = await cloud.get_device(devices[0])
        self.assertIsInstance(device, IotDimmer)
        self.assertEqual(device.model, "HS220")
        self.assertFalse(device.is_on)
        light = device.modules["Light"]
        self.assertEqual(light.brightness, 25)

        await light.set_brightness(60)
        await device.update()
        self.assertEqual(light.brightness, 60, [c for c in self.fake.device.calls if not c[1].startswith('get_')])

        await device.turn_on()
        await device.update()
        self.assertTrue(device.is_on)

        await device.turn_off()
        await device.update()
        self.assertFalse(device.is_on)
        await cloud.close()

    async def test_expired_token_is_refreshed_and_retried(self) -> None:
        cloud = await self._login()
        device = await cloud.get_device((await cloud.get_device_list())[0])
        self.fake.expire_next_passthrough = True
        await device.turn_on()
        await device.update()
        self.assertTrue(device.is_on)
        self.assertEqual(cloud.token["token"], "token-2")
        self.assertEqual(self.saved_tokens[-1]["token"], "token-2")
        await cloud.close()

    async def test_resume_from_saved_token(self) -> None:
        cloud = await self._login()
        saved = dict(cloud.token)
        await cloud.close()
        again = await KasaCloud.kasacloud(client_session=self.session, token=saved)
        self.assertEqual([d["deviceId"] for d in await again.get_device_list()], [DEVICE_ID])
        await again.close()


if __name__ == "__main__":
    unittest.main()
