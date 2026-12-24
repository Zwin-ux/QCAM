extends RefCounted
## A draft in part coordinates. Only the solver can produce a motion result.
var planner
var scene
var group:=Node3D.new()
var bounds:Array=[]
var hit_box:=AABB()
var start:=Vector3.ZERO
var original:Array=[]
var dragging:=false

func build(owner):
	planner=owner
	scene=owner.view.scene
	scene.port.add_child(group)
	scene.fixture_input=handle

func reset():
	dragging=false
	bounds=[]
	for child in group.get_children():
		child.free()
	scene.update_view()

func coordinates(values:Array) -> String:
	var parts:=PackedStringArray()
	for value in values:
		parts.append(String.num(value,10).trim_suffix(".0"))
	return ",".join(parts)

func update_boxes(boxes:Array):
	while group.get_child_count()>boxes.size():
		group.get_child(-1).free()
	bounds=[]
	for i in boxes.size():
		var editable:bool=i>=planner.fixtures.size()
		if group.get_child_count()<=i:
			planner.view.motion.instance(group,BoxMesh.new(),Color("de9428") if editable else Color("ad8251"))
		var block:MeshInstance3D=group.get_child(i)
		var corners:Array=boxes[i].bounds
		var a:Vector3=scene.local_point(corners)
		var b:Vector3=scene.local_point(corners.slice(3))
		block.mesh.size=(a-b).abs()
		block.position=(a+b)*0.5
		if editable:
			bounds=corners
			hit_box=AABB(a.min(b),(a-b).abs())
	scene.update_view()

func handle(event:InputEvent) -> bool:
	if not planner.visible or not planner.fixture.editable:
		dragging=false
		return false
	var camera:Camera3D=scene.camera
	if event is InputEventMouseButton and event.button_index==MOUSE_BUTTON_LEFT:
		if not event.pressed:
			var handled:=dragging
			dragging=false
			return handled
		if bounds.is_empty() or event.shift_pressed or scene.orbit_only:
			return false
		var ray:=camera.project_ray_normal(event.position)
		if absf(ray.y)<0.05:
			return false
		var at:Variant=hit_box.intersects_ray(camera.project_ray_origin(event.position),ray)
		if at==null:
			return false
		start=at
		original=bounds.duplicate()
		dragging=true
		return true
	if dragging and event is InputEventMouseMotion:
		if not (event.button_mask & MOUSE_BUTTON_MASK_LEFT):
			dragging=false
			return false
		var plane:=Plane(Vector3.UP,start)
		var at:Variant=plane.intersects_ray(camera.project_ray_origin(event.position),camera.project_ray_normal(event.position))
		if at!=null:
			var delta:Vector3=(at-start)*scene.diagonal
			var shifted:=original.duplicate()
			for k in [0,3]:
				shifted[k]+=snappedf(delta.x,0.1)
				shifted[k+1]-=snappedf(delta.z,0.1)
			var text:=coordinates(shifted)
			if text.length()<=planner.fixture.max_length:
				planner.view.suite.invalidate()
				planner.fixture.text=text
				planner.refresh()
		return true
	return false
