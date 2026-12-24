extends Node3D
const S = preload("res://solids.gd")
const HARDWARE = preload("res://models/cell.glb")
var meshes := {}
var silver := S.mat("8f9ba2",0.54,0.46)
var edge := S.mat("72818a",0.55,0.48)
var charcoal := S.mat("293b47",0.45,0.34)
var iron := S.mat("465d6b",0.55,0.4)
var dark := S.mat("101a23",0.3,0.37)
var enamel := S.mat("bbc0bd",0.19,0.29)
var amber := S.mat("a57444",0.48,0.38)
var brass := S.mat("bc9159",0.67,0.27)
var teal := S.mat("6a9d97",0.28,0.32)
var warning := S.mat("ff4628")
var camera := Camera3D.new()
var enclosure := preload("res://enclosure.gd").new()
var station:Node3D
var moving:Node3D
var arm:Node3D
var link_a:Node3D
var link_b:Node3D
var hand:Node3D
var fingers:Array
var plate:Node3D
var spindle:Node3D
var left_jaw:Node3D
var right_jaw:Node3D
var interference:Node3D
var mode := 0
var yaw := -0.43
var pitch := 0.33
var distance := 206.0
var focus := Vector3(-24,15,0)
var parameters:Dictionary
var tool:Dictionary
var nominal := false
var h := 0.0
var reach := 0.0
var preview := false

func group(parent:Node, pos:=Vector3.ZERO) -> Node3D:
	var node := Node3D.new()
	parent.add_child(node)
	node.position = pos
	return node

func component(parent:Node3D, part:String, radial:=1.0) -> MeshInstance3D:
	var node:=MeshInstance3D.new()
	node.name=part
	node.mesh=meshes[part]
	# glTF is in metres. The review model uses millimetres.
	node.scale=Vector3(radial,1,radial)*1000
	parent.add_child(node)
	return node

func _ready():
	var library:=HARDWARE.instantiate()
	for node in library.get_children():
		meshes[node.name]=node.mesh
	library.free()
	add_child(camera)
	add_child(enclosure)
	camera.current = true
	camera.near = 0.25
	camera.far = 3500
	camera.fov = 38
	var world := WorldEnvironment.new()
	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color("cad0d3")
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color("f4f7ff")
	env.ambient_light_energy = 0.35
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	var sky := Sky.new()
	var sky_mat := ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color("647584")
	sky_mat.sky_horizon_color = Color("b9c5cc")
	sky_mat.ground_horizon_color = Color("636f74")
	sky_mat.ground_bottom_color = Color("29313c")
	sky.sky_material = sky_mat
	env.sky = sky
	env.tonemap_mode = Environment.TONE_MAPPER_ACES
	world.environment = env
	add_child(world)
	for data in [[Vector3(-50,-28,0),0.65,"fff9ed"],[Vector3(-26,150,0),0.30,"edf1ff"],[Vector3(-38,58,0),0.14,"ebf2ff"]]:
		var lamp := DirectionalLight3D.new()
		add_child(lamp)
		lamp.rotation_degrees = data[0]
		lamp.light_energy = data[1]
		lamp.light_color = Color(data[2])
		lamp.shadow_enabled = data[1] > 0.6
		lamp.directional_shadow_max_distance = 950
		lamp.shadow_bias = 0.035
	warning.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	warning.no_depth_test = true
	warning.render_priority = 2
	station = group(self)
	arm = group(station)
	make_station()
	make_arm()
	set_mode(0)

func bolt(parent:Node3D, pos:Vector3, r:float):
	S.cylinder(parent,pos,r,1.2,edge)
	S.cylinder(parent,pos+Vector3(0,0.65,0),r*0.52,0.2,dark,-1,6)

func make_station():
	S.box(station,Vector3(-100,-86,0),Vector3(820,30,640),dark)
	for i in range(-6,7):
		S.box(station,Vector3(-100,-67,45*i),Vector3(820,9,37),iron)
		S.box(station,Vector3(-100,-62,45*i),Vector3(820,1,36),edge)
	component(station,"Vise")
	S.box(station,Vector3(-110,76,-270),Vector3(2000,700,12),charcoal)
	for x in [-280,-140,0,140]:
		S.box(station,Vector3(x,85,-262),Vector3(2,335,3),dark)
		S.box(station,Vector3(x+70,100,-260),Vector3(120,8,3),silver)
		for i in range(5):
			S.box(station,Vector3(x+70,35+i*6,-260),Vector3(55,2,2),dark)

func joint(parent:Node3D,p:Vector3,r:float):
	for style in [[r,24,enamel],[r*0.83,26,charcoal],[r*0.57,27,edge],[r*0.43,28,enamel]]:
		S.cylinder(parent,p,style[0],style[1],style[2]).rotation.x = PI/2

func make_arm():
	S.cylinder(arm,Vector3(-246,-58,0),36,7,charcoal)
	for a in range(6):
		bolt(arm,Vector3(-246+30*cos(a*PI/3),-54,30*sin(a*PI/3)),2.5)
	S.cylinder(arm,Vector3(-246,-43,0),26,22,enamel,24)
	S.cylinder(arm,Vector3(-246,-28,0),24,8,charcoal)
	S.cylinder(arm,Vector3(-246,-22,0),23,4,teal)
	S.cylinder(arm,Vector3(-246,-5,0),23,31,enamel,17)
	link_a=group(arm,Vector3(-246,10,0))
	link_b=group(arm)
	component(link_a,"Upper")
	component(link_b,"Forearm")
	hand=group(arm)
	joint(hand,Vector3.ZERO,10)
	S.cylinder(hand,Vector3(0,-11,0),9,7,charcoal)
	S.box(hand,Vector3(0,-19,0),Vector3(19,9,80),iron)
	for sign_z in [-1,1]:
		var finger := group(hand)
		fingers.append(finger)
		S.box(finger,Vector3(0,-34,0),Vector3(13,26,6),charcoal)
		S.box(finger,Vector3(0,-42,-4*sign_z),Vector3(12,10,2),edge)

func set_mode(index:int):
	mode=index
	station.visible = mode<2
	enclosure.visible = mode>=3
	if moving:
		moving.visible=mode<3
	match mode:
		0:
			focus=Vector3(-32,3,0)
			distance=255
			yaw=-0.39
			pitch=0.45
		1:
			focus=Vector3(-118,33,0)
			distance=480
			yaw=-0.26
			pitch=0.29
		3,4,5:
			focus=Vector3(0,3,0) if mode!=5 else enclosure.CENTERS[enclosure.focus_index]
			distance=39 if mode==5 else 110
			pitch=PI/2-0.0001 if mode==4 else (1.23 if mode==5 else 0.93)
			yaw=0 if mode==4 else -0.28
		2:
			focus=Vector3(-7,3,0)
			distance=120
			yaw=0
			pitch=0
	update_camera()

func update_camera():
	var ratio := maxf(0.1,get_viewport().get_visible_rect().size.aspect())
	var adjusted := distance*maxf(1.0,1.38/ratio)
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL if mode in [2,4] else Camera3D.PROJECTION_PERSPECTIVE
	camera.size = adjusted*0.68
	camera.position=focus+Vector3(sin(yaw)*cos(pitch),sin(pitch),cos(yaw)*cos(pitch))*adjusted
	camera.look_at(focus)

func configure(t:Dictionary,j:Dictionary,plan:bool):
	if moving:
		moving.free()
	moving=group(self)
	tool=t
	parameters=j
	nominal=plan
	var cut := mode==2
	var jaw = j.plan_jaw if plan else j.jaw
	h = 0.0 if jaw==null else float(jaw)
	reach = t.plan if plan else t.stick
	preview = t.d<=12 and reach>=t.flute and reach<t.overall and t.holder>t.d and jaw!=null and t.flute>=j.depth
	plate=group(moving)
	S.slab(plate,silver,j.depth,cut)
	left_jaw=group(moving)
	right_jaw=group(moving)
	var z:= -17 if cut else 0
	var span:=34 if cut else 68
	S.box(left_jaw,Vector3(-98,-19,z),Vector3(20,20,span),iron)
	S.box(left_jaw,Vector3(-90,-18,z),Vector3(4,22,span),edge)
	S.box(right_jaw,Vector3(22,(h-29)/2,z),Vector3(20,29+h,span),amber)
	S.box(right_jaw,Vector3(14,(h-29)/2,z),Vector3(4,29+h,span),brass)
	if not cut:
		for x in [-100,24]:
			for p in [-20,20]:
				bolt(left_jaw if x<0 else right_jaw,Vector3(x,-9 if x<0 else h-0.8,p),3.5)
	spindle=group(moving)
	interference=group(moving)
	spindle.visible=preview
	if not preview:
		return
	var r:float=t.holder/2
	S.cutter(spindle,t.d/2,t.flute,reach,silver,edge)
	var collet := group(spindle,Vector3(0,reach,0))
	component(collet,"Collet",r/17.0)
	component(collet,"Spindle")
	var clash:float = minf(r+5-t.d/2-12,20)
	var penetration:float = h+j.depth-reach
	if penetration>=0 and clash>=0:
		var width:=maxf(0.4,clash)
		var size:=maxf(0.4,penetration)
		var front:=0.1 if cut else sqrt(maxf(0,r*r-pow(7+t.d/2,2)))
		S.box(interference,Vector3(12+width/2,h-size/2,front),Vector3(width,size,0.32),warning)

func pose(u:float):
	var place:=smoothstep(0,0.21,u)
	var lower:=smoothstep(0.21,0.39,u)
	var release:=smoothstep(0.4,0.47,u)
	var lift:=smoothstep(0.47,0.6,u)
	var back:=smoothstep(0.6,0.80,u)
	plate.position=Vector3(-105*(1-place),54*(1-lower),0)
	left_jaw.position.x=-8*(1-release)
	hand.position=plate.position+Vector3(-60-105*back,38+54*lift,0)
	for i in range(2):
		fingers[i].position.z=(35+8*release)*(2*i-1)
	var delta:=hand.position-link_a.position
	var d:=delta.length()
	var angle:=atan2(delta.y,delta.x)+acos(clampf((d*d+119*119-112*112)/(2*119*d),-1,1))
	link_a.rotation.z=angle
	link_b.position=link_a.position+Vector3(119*cos(angle),119*sin(angle),0)
	link_b.rotation.z=atan2(hand.position.y-link_b.position.y,hand.position.x-link_b.position.x)
	spindle.position=Vector3(5-tool.d/2,lerpf(86,-parameters.depth,smoothstep(0.8,1,u)),0)
	interference.visible=preview and u>=0.9999
