"""Shared workspace colors and dimensions. Qt-free so the design guide can use them too.

Use these for interface controls only. Part geometry, path types and stock plots
have their own data legends. Do not recolor measured data when changing pages.
"""
from dataclasses import dataclass
from string import Template


PROJECTIONS = ("Iso", "XY", "XZ", "YZ")
GAP = 6
CONTROL_HEIGHT = 30                  # content height, before the button border
CONTROL_RADIUS = 5
RAIL_BREAK = 1150
MILL_PATH_BREAK = 1080
MILL_LABEL_BREAK = 1190
ASSEMBLY_BREAK = 1160
PLATE_BREAK = 1100

INK = "#18202b"
MUTED = "#555f6f"
WARNING = "#904908"
FAULT = "#ab3527"
RESULT = "#006b66"


@dataclass(frozen=True)
class Layout:
    """One header and selection language per task, independent of the part."""
    name: str
    finish: str
    logo: tuple[str, str, str]
    header: str
    header_active: str
    indicator: str
    primary: str
    focus: str
    checked: str

    def style(self, rules):
        """Resolve named roles in a trusted, widget-scoped Qt stylesheet."""
        return Template(rules).substitute(
            header=self.header, headerActive=self.header_active,
            indicator=self.indicator, primary=self.primary,
            focus=self.focus, checked=self.checked,
            ink=INK, muted=MUTED, warning=WARNING, fault=FAULT, result=RESULT,
            height=CONTROL_HEIGHT, radius=CONTROL_RADIUS,
        )


MACHINE = Layout(
    "Machine", "graphite", ("#b9c2cd", "#ffffff", "#ff802e"),
    header="#15191e", header_active="#232930", indicator="#ff963f",
    primary="#ff8729", focus="#ffa248", checked="#643717",
)
PLATE = Layout(
    "Plate", "paper", ("#182028", "#444d5a", "#123feb"),
    header="#fcfbfa", header_active="#dce4ff", indicator="#123ee5",
    primary="#103cf2", focus="#103cf2", checked="#dfe7ff",
)
MATERIAL = Layout(
    "Material", "stock", ("#12bfa8", "#60e4ce", "#25c7ad"),
    header="#0c3131", header_active="#143f3d", indicator="#52e7cb",
    primary="#007765", focus="#007566", checked="#a3f2df",
)
LAYOUTS = (MACHINE, PLATE, MATERIAL)
