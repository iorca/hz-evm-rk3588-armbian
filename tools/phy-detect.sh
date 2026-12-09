#!/usr/bin/env bash
# Print every MDIO PHY's silicon ID and bound driver.
# The DT compatible is never matched against a driver; this is the
# authoritative way to see what phylib actually detected.
set -euo pipefail

model_for_id() {
	case "$1" in
		0x001cc916) echo "RTL8211F" ;;
		0x4f51e91b) echo "YT8531" ;;
		0x4f51e91a) echo "YT8531S" ;;
		0x0000010a) echo "YT8511" ;;
		*) echo "unknown" ;;
	esac
}

printf "%-24s %-6s %-12s %-16s %s\n" DEVICE ADDR PHY_ID DRIVER MODEL
found=0
for d in /sys/bus/mdio_bus/devices/*; do
	[[ -d "$d" && -r "$d/phy_id" ]] || continue
	found=1
	dev=$(basename "$d")
	id=$(cat "$d/phy_id")
	drv=$(basename "$(readlink -f "$d/driver" 2>/dev/null || true)")
	[[ "$drv" == "." || -z "$drv" ]] && drv="(none)"
	printf "%-24s %-6s %-12s %-16s %s\n" \
		"$dev" "${dev##*:}" "$id" "$drv" "$(model_for_id "$id")"
done

[[ "$found" -eq 1 ]] || echo "No MDIO PHY devices found (check CONFIG_MDIO_BUS / mdio probe)"
