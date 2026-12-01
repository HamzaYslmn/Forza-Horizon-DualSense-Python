"""Direct /dev/hidraw shim - Linux fallback for the libusb-built hidapi wheel
that can't claim the gamepad interface owned by the hid-playstation driver."""
import array
import fcntl
import glob
import os


def enumerate(vendor_id: int = 0, product_id: int = 0) -> list[dict]:
    out = []
    for node in sorted(glob.glob("/dev/hidraw*")):
        try:
            with open(f"/sys/class/hidraw/{os.path.basename(node)}/device/uevent") as f:
                fields = dict(line.strip().split("=", 1) for line in f if "=" in line)
            bus, vid, pid = (int(p, 16) for p in fields["HID_ID"].split(":"))
        except (OSError, KeyError, ValueError):
            continue
        if (vendor_id and vid != vendor_id) or (product_id and pid != product_id):
            continue
        # HID_UNIQ is the controller's MAC: the hid-playstation driver
        serial = fields.get("HID_UNIQ", "").replace(":", "").lower()
        out.append({"path": node.encode(), "product_id": pid,
                    "bus_type": bus, "serial_number": serial})
    return out


class device:
    _fd = -1

    def open_path(self, path):
        self._fd = os.open(path.decode(), os.O_RDWR | os.O_NONBLOCK)

    def set_nonblocking(self, _nb): pass

    def write(self, data):
        return os.write(self._fd, bytes(data))

    def get_feature_report(self, report_id, length):
        # hidapi semantics: byte 0 of the buffer is the report id on the way in,
        # and the returned list includes that report id at index 0. The kernel
        # fills the rest via the HIDIOCGFEATURE ioctl.
        buf = array.array("B", bytes([report_id]) + bytes(length))
        # HIDIOCGFEATURE(len) = _IOC(READ|WRITE=3, 'H', 0x07, len): dir<<30 | size<<16 | type<<8 | nr
        fcntl.ioctl(self._fd, (3 << 30) | (len(buf) << 16) | (ord("H") << 8) | 0x07, buf, True)
        return list(buf)

    def read(self, size, timeout_ms=0):
        # MARK: catch OSError (EBADF) - fd may close between caller's connected-check and read
        try:
            return os.read(self._fd, size)
        except OSError:  # nothing to read (BlockingIOError), or the fd just closed
            return b""

    def close(self):
        if self._fd >= 0:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = -1
