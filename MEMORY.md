# MEMORY

Fork of iluvdata/PyKasaCloud, kept so the tplink_cloud Home Assistant integration
(fork: eemitev/tplink_cloud) works with the python-kasa that current Home Assistant ships.

- 2026-12-15: upstream pins `python-kasa==0.10.2`; Home Assistant 2026.12 ships 0.13.0, and
  installing the pin would downgrade the library HA's core `tplink` integration uses. The
  library code needed no change for 0.13.0; only the pin was relaxed to `>=0.10.2`.
  Version 2026.12.0.post1, tag `v2026.12.0.post1`.
- `tests/test_cloud.py` fakes wap.tplinkcloud.com and an HS220 v1.0 dimmer (fixture copied
  from python-kasa 0.13.0, `tests/fixtures/iot/HS220(US)_1.0_1.5.7.json`) and drives login,
  device list, brightness/on/off, token refresh and token resume. It passed on python-kasa
  0.10.2 and 0.13.0. Run it where aiohttp and python-kasa are installed:
  `python3 -m unittest discover -s tests`.
- The fake must apply set_* commands before falling back to the fixture, because the
  fixture contains recorded replies to set_* calls. python-kasa sets dimmer brightness
  with `smartlife.iot.dimmer` / `set_dimmer_transition`.
- Only old IOT-protocol Kasa devices work through this library (cloud passthrough); Tapo
  and newer "smart" Kasa devices do not.
- Upstream PR relaxing the pin: not opened yet.
