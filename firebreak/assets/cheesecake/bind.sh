#!/sbin/sh
exec >>/tmp/cheesecake-usb.log 2>&1
echo "Binding Cheesecake TWRP ADB"
for udc in /sys/class/udc/*; do
    [ -e "$udc" ] || continue
    echo "${udc##*/}" > /config/usb_gadget/g1/UDC
done
