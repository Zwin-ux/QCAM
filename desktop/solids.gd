extends RefCounted

# Parametric meshes in millimetres, Y up. Both views use the same part coordinates.
static func mat(hex:String, metal:=0.0, rough:=0.42) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.albedo_color = Color(hex)
	m.metallic = metal
	m.roughness = rough
	m.cull_mode = BaseMaterial3D.CULL_DISABLED
	return m

static func mesh(parent:Node3D, geo:Mesh, pos:Vector3, m:Material) -> MeshInstance3D:
	var o := MeshInstance3D.new()
	o.mesh = geo
	o.material_override = m
	parent.add_child(o)
	o.position = pos
	return o

static func box(parent:Node3D, pos:Vector3, size:Vector3, m:Material) -> MeshInstance3D:
	var g := BoxMesh.new()
	g.size = size
	return mesh(parent,g,pos,m)

static func cylinder(parent:Node3D, pos:Vector3, r:float, h:float, m:Material, top:=-1.0, count:=48) -> MeshInstance3D:
	var g := CylinderMesh.new()
	g.bottom_radius = r
	g.top_radius = r if top < 0 else top
	g.height = h
	g.radial_segments = count
	g.rings = 1
	return mesh(parent,g,pos,m)

static func quad(s:SurfaceTool,a:Vector3,b:Vector3,c:Vector3,d:Vector3):
	# Clockwise triangles for Godot. Emit an explicit face normal for hard machined edges.
	s.set_normal((c-a).cross(b-a).normalized())
	for pt in [a,b,c,a,c,d]:
		s.add_vertex(pt)

static func outline(x:float,w:float,l:float,r:float,h:float,cut:bool) -> PackedVector3Array:
	var pts := PackedVector3Array()
	for corner in range(4):
		var cx := x + (w/2-r)*(1 if corner==0 or corner==3 else -1)
		var cz := (l/2-r)*(1 if corner<2 else -1)
		for step in range(13):
			var a := PI/2*(corner+step/12.0)
			pts.append(Vector3(cx+r*cos(a),h,cz+r*sin(a)))
	if cut:
		pts = pts.slice(26,52)
		pts.insert(0,Vector3(x-w/2,h,0))
		pts.append(Vector3(x+w/2,h,0))
	return pts

static func connect_rings(s:SurfaceTool,a:PackedVector3Array,b:PackedVector3Array,cut:bool):
	for i in range(a.size()-int(cut)):
		var j := (i+1)%a.size()
		quad(s,a[i],a[j],b[j],b[i])

static func slab(parent:Node3D,m:Material,depth:float,cut:bool):
	var s := SurfaceTool.new()
	s.begin(Mesh.PRIMITIVE_TRIANGLES)
	var rings := [
		outline(-38,100,60,1.25,-26,cut),
		outline(-38,100,60,1.25,-0.45,cut),
		outline(-38,99.1,59.1,0.8,0,cut),
		outline(-16,42,24,6,0,cut),
		outline(-16,42,24,6,-depth,cut)]
	for i in range(rings.size()-1):
		connect_rings(s,rings[i],rings[i+1],cut)
	for index in [0,4]:
		var ring:PackedVector3Array = rings[index]
		var center := Vector3(-38 if index==0 else -16,ring[0].y,-10 if cut else 0)
		for i in range(ring.size()):
			s.set_normal(Vector3.DOWN if index==0 else Vector3.UP)
			s.add_vertex(center)
			s.add_vertex(ring[i])
			s.add_vertex(ring[(i+1)%ring.size()])
	mesh(parent,s.commit(),Vector3.ZERO,m)
	if cut:
		for data in [[-88.0,-37.0,0.0],[-37.0,5.0,-depth],[5.0,12.0,0.0]]:
			box(parent,Vector3((data[0]+data[1])/2,(data[2]-26)/2,0),Vector3(data[1]-data[0],26+data[2],0.04),m)

static func cutter(parent:Node3D,r:float,flute:float,stick:float,alloy:Material,edge:Material):
	if stick>flute:
		cylinder(parent,Vector3(0,(stick+flute)*0.5,0),r,stick-flute,alloy)
	cylinder(parent,Vector3(0,flute/2,0),r*0.61,flute,edge)
	var profile := [1.0,1.0,0.96,0.89,0.78,0.65,0.56,0.51,0.5,0.54,0.59,0.75]
	var s := SurfaceTool.new()
	s.begin(Mesh.PRIMITIVE_TRIANGLES)
	var previous := PackedVector3Array()
	for index in range(41):
		var h := flute*index/40.0
		var ring := PackedVector3Array()
		for j in range(36):
			var a := TAU*j/36 - 0.7*h/r
			var radius:float = r*profile[j%12]
			ring.append(Vector3(radius*cos(a),h,radius*sin(a)))
		if index>0:
			connect_rings(s,previous,ring,false)
		previous = ring
	mesh(parent,s.commit(),Vector3.ZERO,alloy)
