#!/usr/bin/env python3
"""Devices on a LAN ask the running app for addresses: real DHCP packets, the real Kea (stdlib only, Linux).

The other tests show that Kea accepts our configuration and our commands. None of them shows that a device gets an
address, so this one does. It runs *inside* the app's container, next to smoke_test.py, and needs NET_ADMIN and
NET_RAW. It builds a LAN out of one virtual cable: Kea listens on one end (`lan0`, which has the server's address) and
this script plays the devices on the other end, with raw Ethernet frames, the way their network cards would send them.
"""
import ipaddress
import os
import random
import socket
import struct
import subprocess
import sys
import time

import smoke_test
from smoke_test import Failure, apply_settings, call, check_log_clean, daemon, last_seq, step, wait_for

SERVER_END = "lan0"                                     # the interface Kea listens on
SERVER = "192.168.1.2"
FIRST, LAST = "192.168.1.100", "192.168.1.120"          # the address pool
LEASE_TIME, MAX_LEASE_TIME = 3600, 7200
DISCOVER, OFFER, REQUEST, ACK, NAK, RELEASE = 1, 2, 3, 5, 6, 7
KINDS = {OFFER: "OFFER", ACK: "ACK", NAK: "NAK"}
COOKIE = bytes([99, 130, 83, 99])
BROADCAST = b"\xff" * 6
NO_ADDRESS = "0.0.0.0"


# ------------------------------------------------------------------ packets
def checksum(data):
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def client_frame(src_mac, dst_mac, src_ip, dst_ip, payload, vlan_tag=None):
    """An Ethernet frame with *payload* sent from the DHCP client port to the server port. *vlan_tag* is the 16 bit
    802.1Q tag (priority << 13 | VLAN number); None sends an ordinary, untagged frame."""
    src, dst = socket.inet_aton(src_ip), socket.inet_aton(dst_ip)
    length = 8 + len(payload)
    udp = struct.pack("!HHHH", 68, 67, length, 0)
    pseudo = src + dst + struct.pack("!BBH", 0, socket.IPPROTO_UDP, length)
    udp = udp[:6] + struct.pack("!H", checksum(pseudo + udp + payload) or 0xFFFF)
    number = random.randrange(1, 65536)
    ip = struct.pack("!BBHHHBBH", 0x45, 0, 20 + length, number, 0, 64, socket.IPPROTO_UDP, 0) + src + dst
    ip = ip[:10] + struct.pack("!H", checksum(ip)) + ip[12:]
    tag = b"" if vlan_tag is None else struct.pack("!HH", 0x8100, vlan_tag)
    return dst_mac + src_mac + tag + b"\x08\x00" + ip + udp + payload


def client_message(kind, xid, mac, options=(), address=NO_ADDRESS, broadcast=False):
    """A DHCP message (RFC 2131). *address* is ``ciaddr``: the address the client already uses, if any."""
    message = struct.pack("!BBBBIHH", 1, 1, 6, 0, xid, 0, 0x8000 if broadcast else 0)
    message += socket.inet_aton(address) + bytes(12) + mac + bytes(10 + 64 + 128) + COOKIE + bytes([53, 1, kind])
    for code, value in options:
        message += bytes([code, len(value)]) + value
    return (message + b"\xff").ljust(300, b"\0")


class Reply:
    """What the server answered."""

    def __init__(self, message):
        self.address = socket.inet_ntoa(message[16:20])
        self.options, i = {}, 240
        while i < len(message) and message[i] != 255:
            if message[i] == 0:
                i += 1
                continue
            code, length = message[i], message[i + 1]
            self.options[code] = self.options.get(code, b"") + message[i + 2:i + 2 + length]
            i += 2 + length
        self.kind = self.options.get(53, b"\0")[0]

    def number(self, code):
        return int.from_bytes(self.options[code], "big") if code in self.options else None

    def addresses(self, code):
        data = self.options.get(code, b"")
        return [socket.inet_ntoa(data[i:i + 4]) for i in range(0, len(data), 4)]

    def text(self, code):
        return self.options.get(code, b"").decode("utf-8", "replace").rstrip("\0")

    def __repr__(self):
        return f"{KINDS.get(self.kind, self.kind)} {self.address}"


def parse_reply(frame, xid, mac, in_use=NO_ADDRESS):
    """The server's answer to the request *xid* of the device *mac*, or None when *frame* is something else.

    This socket sees everything on the cable. A network card does not, so a frame for another card or address, or with a
    wrong checksum, does not count: the device would never get it. *in_use* is the address the device has, if any.
    """
    if len(frame) < 14 + 20 + 8 + 240 or frame[12:14] != b"\x08\x00" or frame[23] != socket.IPPROTO_UDP:
        return None
    header = frame[14:14 + (frame[14] & 15) * 4]
    udp = frame[14 + len(header):14 + int.from_bytes(header[2:4], "big")]
    message = udp[8:]
    if udp[:4] != struct.pack("!HH", 67, 68) or len(message) < 240 or message[0] != 2 or message[236:240] != COOKIE:
        return None
    if message[4:8] != struct.pack("!I", xid) or message[28:34] != mac:
        return None
    if frame[:6] not in (mac, BROADCAST):
        return None
    if header[16:20] not in (message[16:20], socket.inet_aton(in_use), b"\xff" * 4):
        return None
    pseudo = header[12:20] + struct.pack("!BBH", 0, socket.IPPROTO_UDP, len(udp))
    if checksum(header) or (udp[6:8] != b"\0\0" and checksum(pseudo + udp)):
        return None
    return Reply(message)


# ------------------------------------------------------------------ the LAN and its devices
def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read().strip()


def lay_cable():
    """Create the virtual cable. Returns the name of the devices' end."""
    def ip(*args):
        result = subprocess.run(["ip", *args], capture_output=True, text=True)
        if result.returncode:
            raise Failure(f"ip {' '.join(args)}: {(result.stderr or result.stdout).strip()}")

    net = "/sys/class/net"
    ip("link", "add", SERVER_END, "type", "veth")
    other = read(f"{net}/{SERVER_END}/iflink")
    peer = next(name for name in os.listdir(net) if name != SERVER_END and read(f"{net}/{name}/ifindex") == other)
    ip("addr", "add", f"{SERVER}/24", "dev", SERVER_END)
    ip("link", "set", peer, "up")
    ip("link", "set", SERVER_END, "up")
    return peer


class Lan:
    def __init__(self):
        self.end = lay_cable()
        self.server_mac = bytes.fromhex(read(f"/sys/class/net/{SERVER_END}/address").replace(":", ""))
        self.sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0800))
        self.sock.bind((self.end, 0x0800))

    def send(self, frame):
        self.sock.sendto(frame, (self.end, int.from_bytes(frame[12:14], "big")))

    def receive(self, parse, timeout):
        """The first frame that *parse* makes something of, or None after *timeout* seconds."""
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                reply = parse(self.sock.recv(4096))
            except socket.timeout:
                return None
            if reply:
                return reply
        return None


class Device:
    """One network card. *hostname* is the name it tells the server, *lease_time* the lifetime it asks for. *client_id*:
    it sends a client identifier (computers and phones do); *broadcast*: it wants the answers as a broadcast;
    *vlan_tag*: it puts this 802.1Q tag on its packets."""

    def __init__(self, lan, mac, hostname="", lease_time=None, client_id=False, broadcast=False, vlan_tag=None):
        self.lan, self.mac, self.broadcast, self.vlan_tag = lan, mac, broadcast, vlan_tag
        self.raw_mac = bytes.fromhex(mac.replace(":", ""))
        self.wishes = [(55, bytes([1, 3, 6, 12, 15, 51]))]
        if hostname:
            self.wishes.append((12, hostname.encode()))
        if lease_time:
            self.wishes.append((51, struct.pack("!I", lease_time)))
        if client_id:
            self.wishes.append((61, b"\x01" + self.raw_mac))
        self.address = None

    def ask(self, kind, options=(), in_use=None, unicast=False, tries=3, timeout=2.0):
        """Send a message, again when nobody answers (as every client does), and return the answer or None."""
        xid = random.randrange(1, 2 ** 32)
        message = client_message(kind, xid, self.raw_mac, [*options, *self.wishes], in_use or NO_ADDRESS,
                                 self.broadcast)
        for _ in range(tries):
            to = (self.lan.server_mac, SERVER) if unicast else (BROADCAST, "255.255.255.255")
            self.lan.send(client_frame(self.raw_mac, to[0], in_use or NO_ADDRESS, to[1], message, self.vlan_tag))
            reply = self.lan.receive(lambda frame: parse_reply(frame, xid, self.raw_mac, in_use or NO_ADDRESS), timeout)
            if reply:
                return reply
        return None

    def _keep(self, reply, what):
        if reply is None or reply.kind != ACK:
            raise Failure(f"{self.mac}: {what} was answered with {reply}, expected an ACK")
        self.address = reply.address
        return reply

    def get_address(self):
        """What a device does when it is plugged in: DISCOVER, OFFER, REQUEST, ACK."""
        offer = self.ask(DISCOVER)
        if offer is None or offer.kind != OFFER:
            raise Failure(f"{self.mac}: the DISCOVER was answered with {offer}, expected an OFFER")
        return self._keep(self.ask(REQUEST, [(50, socket.inet_aton(offer.address)), (54, offer.options[54])]),
                          f"the REQUEST for the offered {offer.address}")

    def renew(self):
        """What it does after half of the lease time: ask the server directly for more time."""
        return self._keep(self.ask(REQUEST, in_use=self.address, unicast=True), f"renewing {self.address}")

    def come_back(self, address=None):
        """What it does after being switched off and on: ask whether the old address is still right."""
        return self.ask(REQUEST, [(50, socket.inet_aton(address or self.address))])

    def release(self):
        """What it does when it is shut down properly. The server does not answer this."""
        options = [(54, socket.inet_aton(SERVER)), *(w for w in self.wishes if w[0] == 61)]
        message = client_message(RELEASE, random.randrange(1, 2 ** 32), self.raw_mac, options, self.address)
        self.lan.send(client_frame(self.raw_mac, self.lan.server_mac, self.address, SERVER, message, self.vlan_tag))
        self.address = None


# ------------------------------------------------------------------ the test
def expect(what, got, wanted):
    if got != wanted:
        raise Failure(f"{what}: got {got!r}, expected {wanted!r}")


def in_pool(address):
    return ipaddress.ip_address(FIRST) <= ipaddress.ip_address(address) <= ipaddress.ip_address(LAST)


def lan_settings():
    """The app's settings for this LAN, with both server switches on."""
    settings = call("GET", "/api/state")[1]["settings"]
    settings["global"].update(interface=SERVER_END, enable_dhcp6=False, authoritative=True, allow_shared_ips=True)
    settings["dhcp4"]["subnets"] = [{
        "id": 1, "subnet": "192.168.1.0/24", "pools": [{"start": FIRST, "end": LAST}], "router": "192.168.1.1",
        "dns": ["192.168.1.1", "1.1.1.1"], "domain_name": "home.lan", "domain_search": [], "ntp_servers": [],
        "custom_options": [], "lease_time": LEASE_TIME, "max_lease_time": MAX_LEASE_TIME,
        "reservations": [
            {"hw_address": "02:00:00:00:00:03", "ip_address": "192.168.1.50", "hostname": "camera-1"},
            {"hw_address": "02:00:00:00:00:04", "ip_address": "192.168.1.51", "hostname": "laptop"},
            {"hw_address": "02:00:00:00:00:05", "ip_address": "192.168.1.51", "hostname": "laptop-wifi"}]}]
    return settings


def listed_leases():
    return {l["identifier"]: (l["address"], l["hostname"]) for l in call("GET", "/api/leases")[1]["dhcp4"]}


def check_listed(devices):
    listed = listed_leases()
    for device, name in devices:
        expect(f"the lease of {device.mac} in the app", listed.get(device.mac), (device.address, name))


def keep_addresses(devices):
    """Devices that have an address renew it and also get it back after a reboot."""
    for device, _name in devices:
        before = device.address
        device.renew()
        expect(f"{device.mac} after renewing", device.address, before)
        back = device.come_back()
        if back is None or back.kind != ACK or back.address != before:
            raise Failure(f"{device.mac} came back with {before} and was answered with {back}")


def run():
    step("a LAN: Kea on one end of a virtual cable, the devices on the other")
    lan = Lan()
    wait_for(lambda: call("GET", "/api/state")[1], "the Web UI to answer", timeout=90)
    mark = last_seq()
    apply_settings(lan_settings())
    wait_for(lambda: daemon()["running"], f"kea-dhcp4 running on {SERVER_END}")

    step("a new device gets an address and the options of the subnet")
    phone = Device(lan, "02:00:00:00:00:01", "phone", client_id=True)
    ack = phone.get_address()
    if not in_pool(ack.address):
        raise Failure(f"{ack.address} is not in the pool")
    expect("subnet mask", ack.addresses(1), ["255.255.255.0"])
    expect("router", ack.addresses(3), ["192.168.1.1"])
    expect("DNS servers", ack.addresses(6), ["192.168.1.1", "1.1.1.1"])
    expect("domain name", ack.text(15), "home.lan")
    expect("server address", ack.addresses(54), [SERVER])
    expect("lease time", ack.number(51), LEASE_TIME)
    print(f"    {phone.mac} got {ack.address} for {ack.number(51)} s")

    step("a device that asks for a day gets the maximum lease time")
    tv = Device(lan, "02:00:00:00:00:02", "tv", lease_time=86400, broadcast=True)
    expect("lease time", tv.get_address().number(51), MAX_LEASE_TIME)
    if tv.address == phone.address:
        raise Failure(f"two devices got {tv.address}")

    step("a reserved device gets its address and its name")
    camera = Device(lan, "02:00:00:00:00:03", "ipcam")
    ack = camera.get_address()
    expect("reserved address", ack.address, "192.168.1.50")
    expect("reserved name", ack.text(12), "camera-1")

    step("two network cards with one reserved address: the second one gets it when the first has given it back")
    wired = Device(lan, "02:00:00:00:00:04", "laptop", client_id=True)
    wifi = Device(lan, "02:00:00:00:00:05", "laptop", client_id=True)
    expect("the shared address", wired.get_address().address, "192.168.1.51")
    if not in_pool(wifi.get_address().address):
        raise Failure(f"the second card got {wifi.address} while the first one uses the shared address")
    wired.release()
    wait_for(lambda: wired.mac not in listed_leases(), "the released lease to leave the app's list", timeout=10)
    time.sleep(2)                                    # Kea counts in whole seconds; within the same one it is in use
    answer = wifi.ask(REQUEST, in_use=wifi.address, unicast=True)
    if answer is None or answer.kind != NAK:
        raise Failure(f"the second card should be told to start over, but its renewal was answered with {answer}")
    expect("the shared address, now free", wifi.get_address().address, "192.168.1.51")

    step("a device that marks its packets with a priority (VLAN tag with number 0) is served like any other")
    doorbell = Device(lan, "02:00:00:00:00:06", "doorbell", vlan_tag=6 << 13)
    if not in_pool(doorbell.get_address().address):                     # Kea 3.2 does not answer such a device at all
        raise Failure(f"{doorbell.address} is not in the pool")

    devices = [(phone, "phone"), (tv, "tv"), (camera, "camera-1"), (wifi, "laptop-wifi"), (doorbell, "doorbell")]
    step("the app lists their leases")
    check_listed(devices)

    step("the devices renew their addresses and get them back after a reboot")
    keep_addresses(devices)

    step("a device that comes from another network is told to start over")
    guest = Device(lan, "02:00:00:00:00:09", "guest")
    answer = guest.come_back("10.9.8.7")
    if answer is None or answer.kind != NAK:
        raise Failure(f"asking for an address of another network was answered with {answer}, expected a NAK")

    step("after a restart of Kea the devices keep their addresses")
    code, body = call("POST", "/api/restart")
    expect("restart", (code, body.get("ok")), (200, True))
    wait_for(lambda: daemon()["running"], "kea-dhcp4 running again")
    keep_addresses(devices)
    check_listed(devices)
    check_log_clean(mark, "serving the devices")


if __name__ == "__main__":
    sys.exit(smoke_test.main(run, "DHCP CLIENT TEST"))
