extends Node3D

# OpenPocket by TanskiSzymon, CERN-OHL-P-2.0. See examples/openpocket/NOTICE.md.
# Published dimensions, independently checked against this mesh by art/openpocket.py.
const MODEL = preload("res://models/openpocket.glb")
const S = preload("res://solids.gd")
const CENTERS := [Vector3(-21,0,-13),Vector3(21,0,-13),Vector3(-21,0,13),Vector3(21,0,13)]
const DIAMETER := 10.3
const DEPTH := 2.1
const RIM := 9.6
const SUMMARY := "80 × 48 × 12.6 mm shell   ·   Four magnet pockets\nØ10.3 mm   ·   2.1 mm deep   ·   0.9 mm floor at center"
var focus_index:=0
var marks:Node3D
var accent:=S.mat("15745f")
var quiet:=S.mat("66978c")
var cutter:=S.mat("ecac43")
var conflict:=S.mat("ed5337")

func _ready():
	var part:=MODEL.instantiate()
	add_child(part)
	part.scale=Vector3.ONE*1000
	for m in [accent,quiet,cutter,conflict]:
		m.shading_mode=BaseMaterial3D.SHADING_MODE_UNSHADED

func ring(center:Vector3,r:float,width:float,material:Material):
	var geo:=TorusMesh.new()
	geo.inner_radius=maxf(.001,r-width)
	geo.outer_radius=r+width
	geo.rings=72
	geo.ring_segments=8
	var outline:=S.mesh(marks,geo,center,material)
	outline.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF

func mark(t:Dictionary):
	if marks:
		marks.free()
	marks=Node3D.new()
	add_child(marks)
	for i in range(CENTERS.size()):
		ring(CENTERS[i]+Vector3.UP*.06,DIAMETER/2,.15,accent if i==focus_index else quiet)
	if t.d<=40:
		ring(CENTERS[focus_index]+Vector3.UP*.32,t.d/2,.115,cutter if t.d<DIAMETER else conflict)

static func assess(t:Dictionary) -> Dictionary:
	if t.d>=DIAMETER:
		return {"state":"exclude","issue":"The cutter needs room to move inside the 10.3 mm pocket."}
	if t.flute<DEPTH:
		return {"state":"exclude","issue":"The cutting edge does not cover the full 2.1 mm wall."}
	if t.get("repeated",false):
		return {"state":"missing","issue":"Resolve the duplicate tool number in the source library."}
	if t.get("unverified",false) and not t.get("confirmed",false):
		return {"state":"missing","issue":"Verify the tip radius and taper on this cutter before considering it."}
	if t.plan<=RIM+DEPTH:
		return {"state":"missing","issue":"The planned holder reaches below the rim. Inspect the full holder shape."}
	return {"state":"nominal","issue":"Diameter and cutting edge fit on paper. Verify the assembly, stock, fixture and complete path separately."}

static func inspect(tools:Array) -> Dictionary:
	var results:=[]
	var usable:=0
	var pending:=0
	for t in tools:
		var result:=assess(t)
		results.append(result)
		if result.state=="nominal":
			usable+=1
		if result.state=="missing":
			pending+=1
	# No fixture, verified assembly or operation for this imported part.
	return {"results":results,"candidates":usable,"unresolved":pending,"best":-1}
