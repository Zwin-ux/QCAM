extends SubViewportContainer
## Coordinates in the CAD file are Z-up millimetres. Render around the bounds
## centre with a unit diagonal to keep picking stable across different sizes.
signal picked(face:int)
signal missed
signal camera_changed
var clean_canvas:=false
var orbit_only:=false
var fixture_input:Callable
var selection_visible:=true

var port := SubViewport.new()
var camera := Camera3D.new()
var body := MeshInstance3D.new()
var lines := MeshInstance3D.new()
var metal := ShaderMaterial.new()
var shadow:=MeshInstance3D.new()
var ink := StandardMaterial3D.new()
var picker:TriangleMesh
var face_map := PackedInt32Array()
var vertices := PackedVector3Array()
var normals := PackedVector3Array()
var indices := PackedInt32Array()
var faces := []
var origin := Vector3.ZERO
var diagonal := 1.0
var focus := Vector3.ZERO
var yaw := 0.0
var elevation := 0.0
var zoom := 1.0
var pressed := false
var shifted := false
var anchor := Vector2.ZERO
var overlay := Control.new()
var target := Vector3.ZERO
var caption := ""
var obstruction := {}
var floor_gap := {}
var cutter_diameter:=0.0
var cutter_color:=Color.WHITE
var trajectory:=[]
var track:=[]
var contact:=false

func _ready():
	stretch=true
	size_flags_vertical=SIZE_EXPAND_FILL
	mouse_filter=MOUSE_FILTER_STOP
	port.own_world_3d=true
	port.msaa_3d=Viewport.MSAA_4X
	port.render_target_update_mode=SubViewport.UPDATE_ONCE
	add_child(port)
	for node in [body, lines, camera]:
		port.add_child(node)
	var env:=Environment.new()
	env.background_mode=Environment.BG_COLOR
	env.background_color=Color("f3f3f5")
	env.ambient_light_source=Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color=Color("eef4ff")
	env.ambient_light_energy=0.66
	camera.environment=env
	camera.projection=Camera3D.PROJECTION_ORTHOGONAL
	camera.near=0.1
	camera.far=8.0
	for pose in [Vector3(-52,-35,0), Vector3(20,128,0)]:
		var light:=DirectionalLight3D.new()
		port.add_child(light)
		light.rotation_degrees=pose
		light.light_energy=0.82 if pose.x<0 else 0.32
	metal.shader=preload("res://geometry/alloy.gdshader")
	var finish:=MeshInstance3D.new()
	var screen:=QuadMesh.new()
	screen.size=Vector2(2,2)
	finish.mesh=screen
	finish.extra_cull_margin=10
	var lighting:=ShaderMaterial.new()
	lighting.shader=preload("res://geometry/finish.gdshader")
	lighting.render_priority=-100
	finish.material_override=lighting
	finish.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	port.add_child(finish)
	var footprint:=PlaneMesh.new()
	footprint.size=Vector2.ONE
	shadow.mesh=footprint
	var blur:=ShaderMaterial.new()
	blur.shader=preload("res://geometry/ground.gdshader")
	shadow.material_override=blur
	shadow.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	port.add_child(shadow)
	ink.shading_mode=BaseMaterial3D.SHADING_MODE_UNSHADED
	ink.albedo_color=Color("bdbbc0")
	lines.material_override=ink
	body.material_override=metal
	add_child(overlay)
	overlay.mouse_filter=MOUSE_FILTER_IGNORE
	overlay.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
	overlay.draw.connect(draw_guides)
	resized.connect(update_view)
	port.size_changed.connect(update_view,CONNECT_DEFERRED)
	mouse_exited.connect(func(): pressed=false)

func point(values:Array, i:=0) -> Vector3:
	return Vector3(values[i], values[i+2], -values[i+1])

func local_point(values:Array) -> Vector3:
	return (point(values)-origin)/diagonal

func display(part:Dictionary, framing:Array=[]):
	track=[]
	var bounds:Array=part.bounds if framing.is_empty() else framing
	origin=(point(bounds)+point(bounds,3))*0.5
	diagonal=point(bounds).distance_to(point(bounds,3))
	var span:=(point(bounds,3)-point(bounds)).abs()/diagonal
	shadow.visible=part.has("volume") and not part.has("motion")
	shadow.position=Vector3(0.01,-span.y*0.5-0.025,0.018)
	shadow.scale=Vector3(span.x+0.27,1,span.z+0.24)
	faces=part.faces
	vertices.clear()
	for i in range(0,part.vertices.size(),3):
		vertices.append((point(part.vertices,i)-origin)/diagonal)
	indices=PackedInt32Array(part.triangles)
	face_map.clear()
	for id in faces.size():
		for t in int(faces[id].count/3):
			face_map.append(id)
	normals.resize(vertices.size())
	normals.fill(Vector3.ZERO)
	# The kernel duplicates vertices at face boundaries, preserving hard edges.
	for i in range(0,indices.size(),3):
		var a:=indices[i]
		var b:=indices[i+1]
		var c:=indices[i+2]
		var normal:=(vertices[b]-vertices[a]).cross(vertices[c]-vertices[a]).normalized()
		normals[a]+=normal
		normals[b]+=normal
		normals[c]+=normal
		# Godot uses clockwise triangles.
		indices[i+1]=c
		indices[i+2]=b
	for i in normals.size():
		normals[i]=normals[i].normalized()
	picker=null
	lines.mesh=null
	if not part.edges.is_empty():
		var data:=[]
		data.resize(Mesh.ARRAY_MAX)
		data[Mesh.ARRAY_VERTEX]=vertices
		data[Mesh.ARRAY_INDEX]=PackedInt32Array(part.edges)
		var mesh:=ArrayMesh.new()
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_LINES,data)
		lines.mesh=mesh
	preset(0)

func highlight(ids:Array, center:Array, label:String, hit:Dictionary={}, islands:Array=[], gap:Variant=null):
	obstruction=hit
	floor_gap=gap if gap is Dictionary and hit.is_empty() else {}
	var colors:=PackedColorArray()
	colors.resize(vertices.size())
	colors.fill(Color("d0cfd2"))
	for id in ids:
		var f:Dictionary=faces[int(id)]
		for k in range(int(f.start), int(f.start+f.count)):
			colors[indices[k]]=Color("21cbb0")
	for island in islands:
		for id in island.faces:
			var side:Dictionary=faces[int(id)]
			for k in range(int(side.start),int(side.start+side.count)):
				colors[indices[k]]=Color("edb761")
	var arrays:=[]
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX]=vertices
	arrays[Mesh.ARRAY_NORMAL]=normals
	arrays[Mesh.ARRAY_INDEX]=indices
	arrays[Mesh.ARRAY_COLOR]=colors
	var mesh:=ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES,arrays)
	body.mesh=mesh
	if picker==null:
		picker=mesh.generate_triangle_mesh()
	caption=label
	target=local_point(center)
	if not floor_gap.is_empty():
		target=(local_point(floor_gap.start)+local_point(floor_gap.end))*0.5
	update_view()

func preset(index:int):
	yaw=[0.49,0.0,0.0][index]
	elevation=[0.89,PI*0.5,0.0][index]
	fit()

func fit():
	focus=Vector3.ZERO
	zoom=1.0
	update_view()

func detail():
	focus=target
	zoom=0.38
	update_view()

func look_from(direction:Vector3,center:Vector3):
	var axis:=direction.normalized()
	yaw=atan2(axis.x,axis.z) if absf(axis.y)<0.99999 else 0.0
	elevation=asin(clampf(axis.y,-1.0,1.0))
	target=center
	focus=center
	zoom=0.64
	update_view()

func update_view():
	if not is_node_ready() or size.x<1 or size.y<1:
		return
	var basis:=Basis(Vector3.UP,yaw)*Basis(Vector3.RIGHT,-elevation)
	var margin:=clampf((size.x/size.y-1.17)*0.39,0.0,0.112) if clean_canvas else 0.0
	camera.size=(0.956 if clean_canvas else 1.035)*maxf(1.0,size.y/size.x)*zoom
	var lift:=0.032 if clean_canvas else 0.0
	camera.transform=Transform3D(basis,focus+basis.z*3.0-(basis.x*margin+basis.y*lift)*camera.size)
	metal.set_shader_parameter("show_selection",selection_visible)
	# Lift outlines a fraction of a screen pixel to avoid depth fighting.
	lines.position=basis.z*camera.size*0.22/size.y
	port.render_target_update_mode=SubViewport.UPDATE_ONCE
	overlay.queue_redraw()
	camera_changed.emit()

func face_at(pixel:Vector2) -> int:
	if face_map.is_empty() or picker==null:
		return -1
	var hit:=picker.intersect_ray(camera.project_ray_origin(pixel),camera.project_ray_normal(pixel))
	return -1 if hit.is_empty() else face_map[hit.face_index]

func zoom_at(at:Vector2,factor:float):
	var previous:=camera.project_ray_origin(at)
	zoom=clampf(zoom*factor,0.018,7)
	update_view()
	focus+=previous-camera.project_ray_origin(at)
	update_view()

func _gui_input(event:InputEvent):
	if fixture_input.is_valid() and fixture_input.call(event):
		accept_event()
		return
	if event is InputEventMagnifyGesture and event.factor>0:
		zoom_at(event.position,1.0/event.factor)
	elif event is InputEventPanGesture:
		focus+=(camera.basis.x*event.delta.x-camera.basis.y*event.delta.y)*camera.size*12.0/size.y
		update_view()
	elif event is InputEventMouseButton:
		if event.button_index in [MOUSE_BUTTON_LEFT,MOUSE_BUTTON_MIDDLE]:
			if event.pressed:
				anchor=event.position
				pressed=true
				shifted=event.shift_pressed or event.button_index==MOUSE_BUTTON_MIDDLE
			else:
				if pressed and not shifted and not orbit_only and anchor.distance_to(event.position)<4:
					var id:=face_at(event.position)
					if id>=0:
						picked.emit(id)
					else:
						missed.emit()
				pressed=false
		elif event.pressed and event.button_index in [MOUSE_BUTTON_WHEEL_UP,MOUSE_BUTTON_WHEEL_DOWN]:
			zoom_at(event.position,0.86 if event.button_index==MOUSE_BUTTON_WHEEL_UP else 1.0/0.86)
	elif event is InputEventMouseMotion and pressed:
		if shifted:
			focus+=(camera.basis.y*event.relative.y-camera.basis.x*event.relative.x)*camera.size/size.y
		elif anchor.distance_to(event.position)>=4:
			yaw-=event.relative.x*0.008
			elevation=clampf(elevation+event.relative.y*0.008,-PI/2,PI/2)
		update_view()

func set_cutter(diameter:float,tint:Color):
	cutter_diameter=diameter
	cutter_color=tint
	overlay.queue_redraw()

func draw_cutter():
	# Project an XY circle at the opening or at the measured floor gap. It is an
	# annotation and stays visible through the part, like the dimension label.
	var radius:=cutter_diameter/(2.0*diagonal)
	var ring:=PackedVector2Array()
	for i in 97:
		var angle:=TAU*i/96.0
		var offset:=Vector3(cos(angle),0,sin(angle))*radius
		ring.append(camera.unproject_position(target+offset))
	overlay.draw_polyline(ring,Color.WHITE,5.5,true)
	overlay.draw_polyline(ring,cutter_color,3.0,true)

func draw_guides():
	if faces.is_empty() or size.x<200 or size.y<200:
		return
	var font:=get_theme_default_font()
	var base:=Vector2(65,size.y-(136 if not trajectory.is_empty() and size.x<1000 else 65))
	var axis_colors:=[Color("b84c43"),Color("138268"),Color("3e74a9")]
	for i in 3:
		var axis:Vector3=[Vector3.RIGHT,Vector3.FORWARD,Vector3.UP][i]
		var projected:=Vector2(camera.basis.x.dot(axis),-camera.basis.y.dot(axis))
		if projected.length()<0.06:
			continue
		overlay.draw_line(base,base+projected*32,axis_colors[i],2.2,true)
		overlay.draw_string(font,base+projected*43+Vector2(-5,5),"XYZ"[i],HORIZONTAL_ALIGNMENT_LEFT,-1,14,axis_colors[i])
	var units:=diagonal*camera.size/size.y
	var scale:=pow(10,floor(log(175.0*units)/log(10)))
	for multiplier in [5,2]:
		if scale*multiplier/units<=175:
			scale*=multiplier
			break
	var right:=Vector2(size.x-28,size.y-(118 if not trajectory.is_empty() else 33))
	var left:=right-Vector2(scale/units,0)
	var color:=Color("455360")
	for p in [left,right]:
		overlay.draw_line(p-Vector2(0,4),p+Vector2(0,4),color,1.5)
	overlay.draw_line(left,right,color,1.5)
	overlay.draw_string(font,right-Vector2(150,10),String.num(scale,5).trim_suffix(".0")+" mm",HORIZONTAL_ALIGNMENT_RIGHT,150,14,color)
	for segment in track:
		var a:=camera.unproject_position(segment[0])
		var b:=camera.unproject_position(segment[1])
		var length:=a.distance_to(b)
		if length<1:
			continue
		var tint:=Color("ae640b") if segment[2] else Color("146d87")
		overlay.draw_line(a,b,Color(1,1,1,0.7),4,true)
		overlay.draw_line(a,b,tint,1.8,true)
		if length>42:
			var along:=(b-a)/length
			var mid:=(a+b)/2.0
			var side:=along.orthogonal()*4
			overlay.draw_colored_polygon(PackedVector2Array([mid+along*6,mid-along*4+side,mid-along*4-side]),tint)
	if not trajectory.is_empty():
		var start:=camera.unproject_position(trajectory[0])
		var finish:=camera.unproject_position(trajectory[1])
		if start.distance_to(finish)>2:
			overlay.draw_line(start,finish,Color(1,1,1,0.75),4,true)
			overlay.draw_dashed_line(start,finish,Color("146a65"),2,6)
		overlay.draw_circle(start,4,Color("146a65"))
	if caption.is_empty() or not selection_visible:
		return
	if cutter_diameter>0:
		draw_cutter()
	var pt:=camera.unproject_position(target)
	if not floor_gap.is_empty():
		var a:=camera.unproject_position(local_point(floor_gap.start))
		var b:=camera.unproject_position(local_point(floor_gap.end))
		overlay.draw_line(a,b,Color.WHITE,5,true)
		overlay.draw_line(a,b,Color("673b04"),2,true)
		for endpoint in [a,b]:
			overlay.draw_circle(endpoint,5,Color.WHITE)
			overlay.draw_circle(endpoint,3,Color("673b04"))
	if not obstruction.is_empty():
		var start:=camera.unproject_position(local_point(obstruction.start))
		pt=camera.unproject_position(local_point(obstruction.hit))
		overlay.draw_line(start,pt,Color.WHITE,5,true)
		overlay.draw_line(start,pt,Color("c04026"),3,true)
		overlay.draw_circle(start,4,Color("c04026"))
	if clean_canvas or not Rect2(Vector2.ZERO,size).has_point(pt):
		return
	var width:=font.get_string_size(caption,HORIZONTAL_ALIGNMENT_LEFT,-1,16).x+26
	var x:=pt.x+66 if pt.x+width+82<size.x else pt.x-66-width
	var rect:=Rect2(clampf(x,12,size.x-width-12),clampf(pt.y-112,78,size.y-54),width,36)
	var bg:=Color("143c37" if obstruction.is_empty() and not contact else "aa351d")
	overlay.draw_line(pt,rect.get_center(),bg,1.6,true)
	overlay.draw_circle(pt,5,Color.WHITE)
	overlay.draw_circle(pt,3,bg)
	var box:=StyleBoxFlat.new()
	box.bg_color=bg
	box.set_corner_radius_all(7)
	overlay.draw_style_box(box,rect)
	overlay.draw_string(font,rect.position+Vector2(13,24),caption,HORIZONTAL_ALIGNMENT_LEFT,-1,16,Color.WHITE)
