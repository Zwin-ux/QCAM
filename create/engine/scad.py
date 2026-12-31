"""Editable construction source for OpenSCAD. All inserted values are normalized numbers."""

_PLATE = """
difference() {
    linear_extrude(height=thickness) {
        if (corner_radius > 0)
            offset(r=corner_radius)
                square([length-2*corner_radius,width-2*corner_radius], center=true);
        else
            square([length,width], center=true);
    }
    if (hole_diameter > 0)
        for (sx=[-1,1], sy=[-1,1])
            translate([sx*(length/2-inset_x),sy*(width/2-inset_y),0])
                drill(hole_diameter);
    if (slot_width > 0)
        hull()
            for (s=[-1,1])
                translate([s*(slot_length-slot_width)/2,0,0])
                    drill(slot_width);
}
"""
_FLANGE = """
difference() {
    cylinder(d=diameter,h=thickness);
    if (bore_diameter > 0) drill(bore_diameter);
    if (bolt_count > 0)
        for (i=[0:bolt_count-1])
            rotate([0,0,i*360/bolt_count])
                translate([bolt_circle/2,0,0])
                    drill(hole_diameter);
}
"""
_ANGLE = """
difference() {
    translate([-length/2,0,0])
        union() {
            cube([length,width,thickness]);
            cube([length,thickness,height]);
        }
    if (hole_diameter > 0)
        for (s=[-1,1]) {
            x = s*(length/2-inset_x);
            translate([x,(width+thickness)/2,0])
                drill(hole_diameter);
            translate([x,0,(height+thickness)/2])
                rotate([-90,0,0]) drill(hole_diameter);
        }
}
"""


def source(model, *, beta=False):
    product = "QCAM Create" if beta else "Create"
    dimensions = "\n".join(f"{k} = {v};" for k, v in model.items() if k != "kind")
    body = {"plate": _PLATE, "flange": _FLANGE, "angle": _ANGLE}[model["kind"]]
    return (
        f"// {product} · editable dimensions in mm\n"
        "// After edits check all clearances and regenerate the inspection report.\n"
        "// The supplied report applies only to the original part.\n\n" + dimensions + "\n\n$fn = 256;\n"
        "module drill(dia) {\n"
        "    translate([0,0,-0.1]) cylinder(d=dia,h=thickness+0.2);\n"
        "}\n" + body
    )
