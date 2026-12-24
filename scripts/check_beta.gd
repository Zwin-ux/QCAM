extends SceneTree
## Exercise the extracted pack without project files or a live Fusion host.
## Pass the extracted examples directory. Add --live to require Open CASCADE.
func _initialize():
	call_deferred("run_checks")

func require(ok:bool,message:String) -> bool:
	if not ok:
		printerr("Beta check failed · ",message)
		quit(1)
	return ok

func run_checks():
	var args:=OS.get_cmdline_user_args()
	if not require(args.size()>=1 and args[0].is_absolute_path(),"pass the extracted examples directory"):
		return
	var app=load("res://main.tscn").instantiate()
	app.setup.base="user://beta_%s"%Time.get_ticks_usec()
	app.logbook.base=app.setup.base
	root.add_child(app)
	await process_frame
	var v=app.part_view
	var h=v.home
	if not require(h.visible and v.part.is_empty() and not v.visible,"start at Home"):
		return
	if "--offline" in args:
		if not require(v.reader.interpreter().is_empty(),"offline test needs an isolated profile"):
			return
		h.load_file(args[0].path_join("sensor-plate.step"))
		if not require(h.visible and not h.busy and v.part.is_empty() and h.note.text.contains("setup_geometry.py"),"recover from missing reader"):
			return
	h.examples[0].pressed.emit()
	if not require(v.suite.visible and v.canvas.dismissed,"Project opens without a popover"):
		return
	v.canvas.demo_button.pressed.emit()
	if not require(v.motion.visible and v.scene.contact and v.motion.index==2,"Project holder check"):
		return
	v.canvas.home.pressed.emit()
	h.new_button.pressed.emit()
	h.plate.choices[1].pressed.emit()
	if not require(h.plate.slot.visible and not h.plate.save.disabled,"slot preview"):
		return
	h.plate.back.pressed.emit()
	h.examples[0].pressed.emit()
	v.canvas.home.pressed.emit()
	if not require(h.resume.visible and h.visible,"logo leads Home"):
		return
	h.resume.pressed.emit()
	var m=v.motion
	var c=m.choices
	if not require(v.canvas.demo_button.is_visible_in_tree(),"sample entry"):
		return
	var suite=v.suite
	var review=suite.review
	suite.links.drawing.pressed.emit()
	review.mark()
	review.pick(2)
	if not require(review.spacing.text.contains("74 mm") and review.html().contains("<svg"),"project drawing and spacing"):
		return
	suite.links.coverage.pressed.emit()
	if not require(review.reports.size()==10 and review.reports[2].names.size()==2,"feature coverage"):
		return
	review.compare.pressed.emit()
	v.cutters.plan_button.pressed.emit()
	v.planner.run()
	if not require(m.visible and v.part.get("cached_plan",false),"offline slot setup"):
		return
	suite.links.drawing.pressed.emit()
	if not require(review.html().contains("Last slot simulation") and v.selected==2,"reopen slot review"):
		return
	if "--reports" in args:
		review.saved=review.html()
		review.write(args[args.find("--reports")+1].path_join("Part review.html"))
	print("Suite passed · drawing, 74 mm spacing, coverage, slot replay and part review")
	v.canvas.demo_button.pressed.emit()
	if not require(v.scene.contact and c.pair.x>=0 and m.index==2 and c.rows.get_item_metadata(c.selected)==23,"T23 stop"):
		return
	var tip:Vector3=m.tool.position
	c.compare.pressed.emit()
	if not require(tip==m.tool.position and not v.scene.contact and m.report.moves.size()==4 and c.rows.get_item_metadata(c.selected)==27,"T27 match"):
		return
	var report:String=c.render_pair()
	if not require(report.contains("42.8%") and report.contains("8.9344, 26, 17") and report.contains("Bundled simulation"),"offline evidence"):
		return
	if "--reports" in args:
		c.snapshot=report
		c.write_snapshot(args[args.find("--reports")+1].path_join("Tool comparison.html"))
	var record:=OS.get_user_data_dir().path_join("beta-%s.html"%Time.get_ticks_usec())
	c.snapshot=report
	c.write_snapshot(record)
	if not require(FileAccess.get_file_as_string(record)==report,"write and reopen offline comparison"):
		return
	DirAccess.remove_absolute(record)
	print("B1–B3 passed · QCAM ",ProjectSettings.get_setting("application/config/version")," · matched T23 and T27")
	if "--live" in args:
		v.import_part(args[0].path_join("clamp.qsweep"))
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		if not require(v.title.text=="clamp.qsweep" and v.scene.contact,"read job and STEP · "+v.message.text):
			return
		var path:String=args[0].path_join("motion-library.json")
		v.drop_files(PackedStringArray([path]))
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		if not require(c.pair.x>=0 and c.rows.get_item_metadata(c.pair.x)==23 and c.rows.get_item_metadata(c.pair.y)==27 and c.render_pair().contains("Local calculation"),"local comparison · "+v.message.text):
			return
		var edited:Dictionary=JSON.parse_string(FileAccess.get_file_as_string(path))
		edited.data[0].geometry.LB=24
		edited.data[1].geometry.LB=18
		c.load_doc(edited,"edited.json")
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		if not require(c.pair.x>=0 and c.rows.get_item_metadata(c.pair.x)==27 and c.rows.get_item_metadata(c.pair.y)==23,"changed projection · "+v.message.text):
			return
		print("B4 passed · local STEP and edited library reversed the result")
		h.new_part()
		var dest:=OS.get_user_data_dir().path_join("plate-%s.step"%Time.get_ticks_usec())
		h.plate.select(true)
		h.plate.edits[0].text="123"
		h.plate.update()
		h.plate.create_part(dest)
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		if not require(v.part.get("step_source")==dest and is_equal_approx(v.part.size[0],123.0) and v.part.features[0].kind=="Slot","new STEP · "+h.note.text):
			return
		var digest:=FileAccess.get_sha256(dest)
		if not require(suite.visible and suite.links.properties.visible and not suite.examples_label.visible and suite.part_details().contains(digest) and not suite.part_details().contains(dest.get_base_dir()),"real project properties"):
			return
		h.new_part()
		h.plate.create_part(dest)
		if not require(h.plate.visible and h.note.text.contains("preserved") and digest==FileAccess.get_sha256(dest),"refuse overwrite"):
			return
		h.cancel_new()
		v.canvas.home.pressed.emit()
		h.list.get_child(0).get_child(0).pressed.emit()
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		DirAccess.remove_absolute(dest)
		if not require(not h.visible and v.part.step_id==digest,"reopen new STEP from Recent"):
			return
		print("Home passed · New, exclusive STEP write, reimport, logo and Resume")
	h.clear_history()
	if "--proof" in args:
		var file:=FileAccess.open(args[args.find("--proof")+1],FileAccess.WRITE)
		if not require(file!=null,"write proof"):
			return
		file.store_string(str(ProjectSettings.get_setting("application/config/version"))+(" live" if "--live" in args else " offline"))
		file.close()
	quit()
