# Vendor BSP device tree sources (reference only)

These are the **vendor BSP** device tree sources for the HZ-EVM-RK3588 board,
taken from the vendor SDK:

```
01_HZ-EVM-RK3588_LINUX6.1_V1.2.0/kernel-6.1/arch/arm64/boot/dts/rockchip/
```

**Not used by the build.** The repo builds against mainline Linux 6.18,
where these files would not compile as-is (different compatible strings,
rockchip-private bindings such as `rockchip,multicodecs-card` /
`rockchip,hdmi`, and a different SoC dtsi include chain: `rk3588j.dtsi` +
`rk3588-evb.dtsi` + `rk3588-rk806-single.dtsi` + `rk3588-linux.dtsi`
instead of mainline's `rk3588.dtsi`).

They are kept for cross-validation: when a board-level value in the
mainline DTS is in doubt (a rail voltage, a GPIO polarity, whether a
peripheral was enabled by the vendor), this is the source of truth for
what the vendor shipped.

## Files

| File | What it is |
|---|---|
| `HZ-EVM-RK3588.dts` | 216 bytes, just includes the .dtsi |
| `HZ-EVM-RK3588.dtsi` | the board-level overrides (this is the interesting one) |
| `HZ-EVM-RK3588 copy.dtsi` | 33 KB, a longer variant of the same |
| `HZ-EVM-RK3588.dtsi.pre-pcie2x1l1-off-20261205` | vendor snapshot before the pcie2x1l1 pin group was turned off |
| `HZ-EVM-RK3588_MIPI_DSI.dtsi` | MIPI DSI panel overlay |
| `HZ-EVM-RK3588_OV5695.dtsi` | camera overlay (OV5695) |
| `HZ-EVM-RK3588_Ubuntu.dts` | Ubuntu variant |

The `.dtb` binaries are deliberately not included.

## Notable differences vs the mainline DTS in this repo

- **`es8388_sound` is `status = "okay"` in the BSP.** It was disabled in
  the mainline port because the codec does not answer on I2C - a
  bring-up workaround, not a vendor decision. The BSP uses the private
  `compatible = "rockchip,multicodecs-card"` with `hp-det-gpio` and ADC
  polling inside the card node. Mainline has no driver for that binding,
  so the port now uses `simple-audio-card` with
  `simple-audio-card,hp-det-gpios = <&gpio0 RK_PD3 GPIO_ACTIVE_HIGH>`
  plus a separate `adc-keys` node for the play/pause button. The mainline
  `es8328` driver also needs `AVDD/DVDD/HPVDD/PVDD-supply`, which the BSP
  driver omitted; those are wired to `avcc_1v8_s0` / `vcc_3v3_s0`.
- **`hdmiin-sound`** uses `compatible = "rockchip,hdmi"` (rockchip-private)
  in the BSP; the mainline node also carries that binding and stays
  `disabled` until a mainline binding check is done.
- **`hp-det-gpio` polarity**: BSP says `GPIO_ACTIVE_HIGH`; the mainline
  sound node now states the same polarity explicitly via
  `simple-audio-card,hp-det-gpios`.
- **`version = "v1.0.0_20250515"`** and `compatible` includes
  `"rockchip,rk3588-evb7-lp4-v10"` - the board is derived from the EVB.
