extends Node
## "Six millimetres" production camera. Only load in an isolated copy of desktop.
var folder:String
var examples:String
var records:FileAccess
var count:=0
var app
var job
var model

func _ready():
	folder=ProjectSettings.get_setting("capture/folder","")
	if folder.is_empty():
		return
	examples=folder.get_base_dir().path_join("examples")
	DirAccess.make_dir_recursive_absolute(folder)
	records=FileAccess.open(folder.path_join("poses.txt"),FileAccess.WRITE)
	if records==null:
		get_tree().quit(1)
		return
	await get_tree().process_frame
	get_window().size=Vector2i(1920,1080)
	get_window().gui_disable_input=true
	app=get_tree().current_scene.part_view
	app.home.history_path="user://capture_%s.json"%Time.get_ticks_usec()
	app.home.load_history()
	app.home.refresh()
	job=app.motion
	model=app.scene
	await settle()
	await production()

func settle():
	while app.reader.pid>0:
		await get_tree().process_frame
	for i in 6:
		await get_tree().process_frame

func fail(reason:String):
	records.store_line("FAILED "+reason+" "+app.message.text)
	records.close()
	get_tree().quit(1)

func load_file(file:String) -> bool:
	app.import_part(examples.path_join(file))
	await settle()
	if app.reference.visible:
		return app.reference.title.text==file.get_file()
	return app.title.text==file.get_file()

func frame(shot:String,raw:=false):
	await RenderingServer.frame_post_draw
	var pixels:Image=(model.port if raw else get_window()).get_texture().get_image()
	var point:Vector2=model.camera.unproject_position(model.target)
	var file:="%04d.jpg"%count
	if pixels.save_jpg(folder.path_join(file),0.99)!=OK:
		fail("Saving "+file)
		return
	records.store_line(JSON.stringify({"shot":shot,"file":file,"width":pixels.get_width(),"height":pixels.get_height(),"target":[point.x,point.y],"contact":model.contact}))
	records.flush()
	count+=1

func lens(angle:float,altitude:float,scale:float,xyz:Array):
	model.yaw=angle
	model.elevation=altitude
	model.zoom=scale
	model.focus=model.local_point(xyz)
	model.update_view()

func project_tour():
	app.home.example(0)
	await settle()
	app.canvas.dismiss()
	await settle()
	await frame("plain")
	app.suite.links.model.release_focus()
	await settle()
	if not app.suite.visible or not app.canvas.dismissed:
		return fail("Project sidebar")
	for i in 114:
		var u:=smoothstep(0.0,1.0,i/113.0)
		lens(-1.12+0.74*u,0.66+0.42*u,1.15-0.25*u,[0,0,8])
		await frame("project")
	app.select(1)
	await settle()
	for i in 42:
		var u:=smoothstep(0.0,1.0,i/41.0)
		lens(-0.38+0.16*u,1.08+0.09*u,0.90-0.18*u,[-15*u,0,8])
		await frame("picked")
	app.suite.details()
	await settle()
	await frame("faces")
	app.suite.inspect()
	app.suite.toggle()
	app.home.start()
	await settle()

func production():
	await frame("home")
	await project_tour()
	app.home.new_part()
	var plate=app.home.plate
	plate.select(true)
	await settle()
	for i in 48:
		var u:=smoothstep(0,1,i/47.0)
		plate.edits[3].text=str(24+roundi(u*36))
		plate.update()
		plate.preview.yaw=0.24+u*0.46
		plate.preview.update_view()
		await frame("new")
	app.home.cancel_new()
	app.home.example(0)
	app.suite.toggle()
	await settle()
	# The main story comes from one STEP file, one library, one generated job.
	if not await load_file("sensor-plate.step"):
		return fail("STEP")
	app.select(1)
	for i in 56:
		var u:=smoothstep(0,1,i/55.0)
		lens(0.21+0.24*u,1.34-0.46*u,1.08-0.08*u,[0,0,8])
		await frame("part")
	var review=app.suite.review
	review.enter(true)
	review.mark()
	await settle()
	await frame("measure")
	review.pick(2)
	await settle()
	if not review.spacing.text.contains("74 mm"):
		return fail("Spacing")
	await frame("distance")
	review.leave()
	app.select(1)
	if not await load_file("motion-library.json"):
		return fail("Fusion library")
	await frame("library")
	app.reference.use_library()
	await settle()
	if not app.cutters.visible or not app.cutters.identify.text.contains("T23"):
		return fail("Selected cutter")
	for i in 48:
		var u:=smoothstep(0,1,i/47.0)
		lens(0.45-0.56*u,0.88+0.13*u,1.0-0.44*u,[-30*u,0,8])
		await frame("dimensions")
	var setup=app.planner
	setup.open()
	setup.toggle_box()
	if setup.request().has("error"):
		return fail("Fixture")
	await settle()
	for i in 60:
		var u:=smoothstep(0,1,i/59.0)
		setup.fixture.text=setup.preview.coordinates([-46-7*(1-u),-1,16,-43-7*(1-u),1,32])
		setup.refresh()
		lens(-0.11-0.66*u,1.01-0.45*u,0.56-0.08*u,[-30-5*u,0,8+7*u])
		await frame("box")
	setup.run()
	await settle()
	if not job.visible or not model.contact or app.part.get("cached_plan",true) or job.index!=1:
		return fail("Expected local stop")
	var witness:Array=job.report.moves.back().hit.witness
	if witness==null:
		return fail("Missing witness")
	get_window().content_scale_size=Vector2i(1920,1080)
	await settle()
	for i in 100:
		var u:=i/99.0
		job.jump(1,smoothstep(0.0,0.58,u))
		lens(-1.96-0.58*u,0.23+0.18*u,0.36-0.12*u,[-41,0,28])
		await frame("impact",true)
	get_window().content_scale_size=Vector2i(1440,900)
	await settle()
	for i in 56:
		var u:=smoothstep(0,1,i/55.0)
		lens(-2.54-0.38*u,0.41+0.07*u,0.52+0.31*u,[-36+29*u,0,26])
		await frame("stop")
	app.drop_files(PackedStringArray([examples.path_join("motion-library.json")]))
	await settle()
	var options=job.choices
	if options.results.size()!=3:
		return fail("Expected three simulations")
	for number in [23,27]:
		var row:=-1
		for i in options.results.size():
			if options.rows.get_item_metadata(i)==number:
				row=i
		if row<0:
			return fail("Missing tool")
		options.select(row)
		if number==27:
			if model.contact or job.report.moves.size()!=7:
				return fail("Expected seven completed moves")
			job.jump(1,app.part.motion.moves.back().hit.fraction)
		await settle()
		for i in 36:
			var u:=(i+(36 if number==27 else 0))/71.0
			lens(-2.92+0.51*u,0.48-0.17*u,0.83-0.17*u,[-7-17*u,0,26])
			await frame("tool"+str(number))
	get_window().content_scale_size=Vector2i(1920,1080)
	await settle()
	for i in 88:
		var u:=i/87.0
		job.jump(1,lerpf(float(app.part.motion.moves.back().hit.fraction),1.0,smoothstep(0.1,1.0,u)))
		lens(-2.54+0.83*u,0.41-0.21*u,0.24+0.12*u,[-41,0,28])
		await frame("reach",true)
	get_window().content_scale_size=Vector2i(1440,900)
	await settle()
	for i in 120:
		var u:=i/119.0
		job.jump(2+i/24,(i%24)/23.0)
		lens(-1.71+0.81*u,0.42+0.16*u,0.57+0.3*u,[-30+22*u,0,25])
		await frame("finish")
	if not job.at_end() or model.contact:
		return fail("Final state")
	await frame("result")
	if not await load_file("camera-nest-mm.dxf"):
		return fail("DXF")
	var drawing=app.reference
	var segments:PackedVector2Array=drawing.lines
	for i in 50:
		var pairs:=ceili(segments.size()*0.5*smoothstep(0,1,(i+1)/42.0))
		drawing.lines=segments.slice(0,pairs*2)
		drawing.drawing.queue_redraw()
		await frame("drawing")
	drawing.leave()
	if not await load_file("openpocket/openpocket-shell.stl"):
		return fail("STL")
	for i in 55:
		var mesh=drawing.mesh
		mesh.elevation=0.47+i*0.01
		mesh.yaw=-0.67+i*0.016
		mesh.update_view()
		await frame("mesh")
	drawing.leave()
	app.sample()
	await settle()
	for i in 90:
		var t:=smoothstep(0,1,i/89.0)
		lens(0.12+0.48*t,1.06-0.34*t,0.89+0.45*t,[0,0,8])
		await frame("signature",true)
	app.home.clear_history()
	records.close()
	get_tree().quit()
