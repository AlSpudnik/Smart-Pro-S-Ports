#!/bin/sh
# toggle_wifialive status refresh: 1 = keep network alive in standby.
value=0
[ -f /mnt/UDISK/.tg5050-setup/wifi-alive ] && value=1
mkdir -p /tmp/trimui_osd/toggle_wifialive/
echo $value > /tmp/trimui_osd/toggle_wifialive/status
