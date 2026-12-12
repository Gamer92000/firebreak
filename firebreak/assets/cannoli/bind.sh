#!/sbin/sh
exec >>/tmp/cannoli-usb.log 2>&1
echo "Binding Cannoli TWRP ADB"

attempt=0
while [ "$attempt" -lt 30 ]; do
    for udc in /sys/class/udc/*; do
        [ -e "$udc" ] || continue
        echo "Found UDC: ${udc##*/}"
        echo "${udc##*/}" > /config/usb_gadget/g1/UDC
        echo "Bound UDC"
        exit 0
    done
    attempt=$((attempt + 1))
    sleep 1
done

echo "ERROR: No UDC found after 30 seconds"
