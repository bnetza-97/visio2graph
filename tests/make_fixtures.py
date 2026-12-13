"""Builds deliberately messy synthetic diagrams that exercise every pipeline stage."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from vsdx_builder import Sh, write_vsdx, VDX_SAMPLE   # noqa: E402


def text_box(sid, x, y, text, w=1.2, h=0.25):
    return Sh(sid, x, y, w, h, text=text, pattern=0, fill_pattern=0, geom=None)


def masters():
    return [
        (0, "Router", [Sh(5, 0.5, 0.5, 1, 1, children=[Sh(6, 0.5, 0.5, 0.8, 0.8, fill="#00aa00")])]),
        (1, "Firewall", [Sh(5, 0.5, 0.4, 1, 0.8, kind="Foreign", image="img1", geom=None)]),
        (2, "Workgroup switch", [Sh(5, 0.6, 0.3, 1.2, 0.6)]),
        (3, "Multilayer switch.23", [Sh(5, 0.6, 0.3, 1.2, 0.6)]),
        (4, "Server", [Sh(5, 0.4, 0.5, 0.8, 1.0)]),
        (5, "Dynamic connector", [Sh(5, one_d=((0, 0), (1, 0)))]),
        (6, "Cloud", [Sh(5, 0.7, 0.4, 1.4, 0.8)]),
        (7, "Title block", [Sh(5, 1.25, 0.4, 2.5, 0.8)]),
        (8, "Ethernet", [Sh(5, 2, 0.1, 4, 0.2)]),
        (9, "Switch", [Sh(5, 0.6, 0.3, 1.2, 0.6)]),
        (10, "ACME gizmo 9000", [Sh(5, 0.5, 0.5, 1, 1)]),
    ]


def inst(sid, master, x, y, **kw):
    return Sh(sid, x, y, None, None, master=master, geom=None, **kw)


def campus(path):
    core = [
        # coloured area boxes: one with its own text, one with a loose text field inside
        Sh(100, 4.5, 7.5, 7, 4.5, fill="#ffff99", text="Core Network\n10.10.0.0/24"),
        Sh(101, 12.5, 7.5, 6, 4.5, fill="#cce5ff"),
        text_box(102, 11.2, 9.5, "Server VLAN 20 - 10.20.0.0/24", w=2.6),
        # devices
        inst(1, 0, 2, 8.5, text="rtr-edge-01", children=[Sh(11, 0.5, 0.5, None, None, master_shape=6, geom=None)]),
        inst(2, 1, 5, 8.5),                                   # firewall icon without text ...
        text_box(20, 5, 7.8, "fw-dmz-01"),                    # ... its name floats below, on top of a line
        inst(3, 2, 5, 6.3, text="sw-core-01"),
        Sh(4, 2, 6.3, 1, 0.6, text="legacy-box"),             # hand-drawn rectangle used as a device
        inst(5, 6, 2, 10.4, text="Internet"),
        inst(6, 4, 11, 8.2, props={"IPAddress": "10.20.0.10", "NetworkName": "srv-app-01", "Manufacturer": "Dell"}),
        inst(7, 4, 13.5, 8.2, text="srv-db-01\n.11"),
        Sh(8, 12.25, 6.5, 4, 0.2, master=8, geom=None),       # ethernet bus with control-handle glue
        inst(9, 3, 12.25, 5.75),
        text_box(21, 13.6, 5.75, "sw-dist-01"),
        inst(60, 10, 15, 9.2),                                # unknown vendor stencil, no text
        # links
        Sh(30, master=5, one_d=((2, 10.0), (2, 9.0))),
        Sh(31, master=5, one_d=((2.5, 8.5), (4.5, 8.5)), text="10.99.0.0/30"),
        text_box(40, 2.85, 8.7, ".1", w=0.3, h=0.2),
        text_box(41, 4.15, 8.7, ".2", w=0.3, h=0.2),
        Sh(32, one_d=((5, 8.05), (5, 6.65))),                 # plain line, not glued
        text_box(42, 5.3, 6.85, ".254", w=0.4, h=0.2),
        text_box(43, 4.55, 6.85, "Gi1/0/1", w=0.6, h=0.2),
        Sh(33, master=5, one_d=((2, 8.0), (2, 6.6)), pattern=2),
        Sh(34, master=5, one_d=((5.6, 6.3), (7.5, 6.3))),     # dangling end
        Sh(35, 8.625, 5.49, 7.25, 0.98, geom=[(0, 0.98), (0, 0), (7.25, 0), (7.25, 0.43)]),   # freeform polyline
        # a user-made group holding two devices and their link
        Sh(50, 13, 2.5, 5, 2, geom=None, children=[
            inst(51, 9, 1, 1, text="sw-acc-01"),
            inst(52, 4, 4, 1, text="srv-backup-01\n10.30.0.5"),
            Sh(53, master=5, one_d=((1.6, 1), (3.6, 1))),
        ]),
        Sh(90, 15.5, 0.6, 2.5, 0.8, master=7, text="ACME Campus Network\nRev 3", geom=None),
        text_box(91, 1.5, 1.0, "Draft - do not distribute", w=2.5),
    ]
    core_conn = [(30, "BeginX", 5, "PinX"), (30, "EndX", 1, "PinX"), (31, "BeginX", 1, "PinX"),
                 (31, "EndX", 2, "PinX"), (33, "BeginX", 1, "PinX"), (33, "EndX", 4, "PinX"),
                 (34, "BeginX", 3, "PinX"), (8, "Controls.Row_1", 6, "PinX"), (8, "Controls.Row_2", 7, "PinX"),
                 (8, "Controls.Row_3", 9, "PinX")]
    dmz = [
        inst(1, 9, 3, 5, text="SW-CORE-01"),                  # same switch, other symbol, other case
        text_box(10, 3, 4.4, "10.10.0.254"),
        inst(2, 1, 7, 5, text="fw-dmz-01"),
        Sh(3, master=5, one_d=((3.6, 5), (6.5, 5)), text="Po1"),
        inst(4, 4, 7, 2.5, text="web01.example.com"),
        Sh(5, one_d=((7, 4.55), (7, 3.05))),
        inst(6, 10, 3, 2.5, text="mystery-box"),
        Sh(7, one_d=((3, 4.65), (3, 3.05)), fill=None),
    ]
    dmz_conn = [(3, "BeginX", 1, "PinX"), (3, "EndX", 2, "PinX")]
    frame = [Sh(1, 5.5, 0.5, 4, 0.5, text="Confidential")]
    write_vsdx(path, masters(), [
        {"name": "Core", "w": 17, "h": 11, "shapes": core, "connects": core_conn, "layers": ["Network", "Notes"]},
        {"name": "DMZ", "w": 11, "h": 8.5, "shapes": dmz, "connects": dmz_conn},
        {"name": "Frame", "bg": True, "w": 11, "h": 8.5, "shapes": frame},
    ], media={"img1.png": b"\x89PNG fake firewall icon"})


def build(outdir):
    os.makedirs(outdir, exist_ok=True)
    campus(os.path.join(outdir, "campus.vsdx"))
    with open(os.path.join(outdir, "legacy_wan.vdx"), "w", encoding="utf-8") as f:
        f.write(VDX_SAMPLE)
    return outdir


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "fixtures")))
