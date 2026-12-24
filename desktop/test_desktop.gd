extends SceneTree
const Screen = preload("res://geometry/cutter_screen.gd")
const Tools = preload("res://tools.gd")
const Shop = preload("res://workshop.gd")
const Review = preload("res://review.gd")
var failures := 0
var checks := 0

func check(ok:bool,desc:String):
	checks+=1
	if not ok:
		printerr("Failed: ",desc)
		failures+=1

func _initialize():
	call_deferred("run_tests")

func run_tests():
	var app=preload("res://main.tscn").instantiate()
	var base:="user://qa_%s_%d"%[Time.get_ticks_usec(),randi()]
	app.setup.base=base
	app.logbook.base=base
	root.add_child(app)
	await process_frame
	check(app.part_view.home.visible and app.part_view.part.is_empty() and not app.part_view.visible and not app.workbench.visible,"launch at Home without a demo")
	await check_home(app)
	app.part_view.home.examples[0].pressed.emit()
	check(app.part_view.visible and not app.part_view.home.visible,"explicit example opens part inspection")
	app.part_view.canvas.sidebar.pressed.emit()
	await check_canvas(app)
	await check_project(app)
	app.part_view.close_view()
	check(app.setup.visible and not app.inspector.visible,"workshop opens on setup")
	check(not app.setup.resume.visible and app.cell.mode==1,"example workcell")
	app.switch_part(true)
	await process_frame
	check(app.case_mode and app.cell.enclosure.visible and not app.cell.moving.visible,"public part loaded from startup")
	check(app.cell.mode==3 and app.evaluated.best==-1 and app.evaluated.candidates==3,"sizing never approves an assembly")
	check(app.review_text().contains("OpenPocket") and not app.review_text().contains("Jaw gap"),"isolated part review")
	check(not app.play.is_visible_in_tree() and not app.fields.margin.is_visible_in_tree(),"no unrelated setup controls")
	app.toggle_play()
	check(not app.running,"no machine animation for enclosure")
	app.change_mode(1)
	check(app.cell.mode==4 and app.cell.camera.projection==Camera3D.PROJECTION_ORTHOGONAL,"top view")
	for position in range(4):
		app.change_mode(1)
		app.zoom(0.88)
		app.pan(Vector2(10,-4))
		var pixel:Vector2=app.drawing.on_screen(app.cell.enclosure.CENTERS[position])
		check(app.pocket_at(pixel)==position,"pick correct pocket after pan and zoom")
		check(app.pocket_at(app.drawing.on_screen(Vector3.ZERO))==-1,"ignore top view background")
		var click:=InputEventMouseButton.new()
		click.position=pixel
		click.button_index=MOUSE_BUTTON_LEFT
		click.pressed=true
		app.navigate(click)
		click.pressed=false
		app.navigate(click)
		check(app.pocket_at(pixel)==-1,"no hidden hits from a perspective view")
		check(app.cell.mode==5 and app.cell.focus==app.cell.enclosure.CENTERS[position],"pocket closeup")
		check(app.cell.enclosure.marks.get_child_count()==5,"four pocket outlines and tool ring")
		for mark in app.cell.enclosure.marks.get_children():
			check(mark.cast_shadow==GeometryInstance3D.SHADOW_CASTING_SETTING_OFF,"outlines cannot look like extra holes")
	app.switch_part(false)
	check(app.cell.moving.visible and not app.cell.enclosure.visible and app.state.text=="Hold for review","return to fixture")
	app.reset_example()
	await process_frame
	check(app.inspector.visible and not app.setup.visible,"enter example")
	var collet:AABB=app.cell.meshes[&"Collet"].get_aabb()
	check(absf(collet.size.x*1000-34)<0.02 and absf(collet.position.y)<0.00001,"glTF nose and holder size")
	var vise:AABB=app.cell.meshes[&"Vise"].get_aabb()
	check(absf(vise.size.x*1000-209.5)<0.1 and absf(vise.position.y*1000+61.5)<0.02,"vise span and base height")
	for window_size in [Vector2i(1024,680),Vector2i(1280,800),Vector2i(2560,1440)]:
		root.size=window_size
		await process_frame
		await process_frame
		var bounds:Rect2=app.get_rect()
		check(bounds.encloses(app.next_tool.get_global_rect()),"compare within window %s"%window_size)
		check(bounds.encloses(app.tool_select.get_global_rect()),"selector within window %s"%window_size)
		check(app.viewport_box.size.x>600 and app.viewport_box.size.y>400,"workspace %s"%window_size)
		check(app.viewport_box.get_global_rect().end.x<=app.inspector.global_position.x,"separate inspector %s"%window_size)
	check(app.state.text=="Hold for review","initial state")
	check(app.evaluated.best==1 and app.evaluated.gap==4,"Shop A proposes T7")
	await check_log(app,base)
	app.reset_example()
	check(app.sheet.get_ok_button().get_theme_color("font_focus_color").srgb_to_linear().get_luminance()<0.25,"readable focus color")
	check(app.sheet_text.get_theme_color("font_readonly_color").srgb_to_linear().get_luminance()<0.1,"readable review sheet")
	check(app.review_text().contains("T7") and app.review_text().contains("-4.000"),"review sheet includes evidence")
	app.reset_example(1)
	check(app.evaluated.best==-1 and app.evaluated.unresolved==0 and app.tools.size()==2,"Shop B has no match")
	check(not app.review_text().contains("T7"),"no tool leakage between shops")
	app.reset_example()
	var ranked:Array=app.tools.duplicate(true)
	ranked[0].plan=30.0
	ranked[0].stick=30.0
	check(Tools.shortlist(ranked,app.job).best==1,"ranks by limiting clearance")
	ranked[0].plan=32.0
	ranked[0].stick=32.0
	check(Tools.shortlist(ranked,app.job).best==0,"ties preserve library order")
	check(app.cell.interference.get_child_count()==1,"interference geometry")
	check(app.cell.reach==24,"measured stickout")
	app.choose_basis(true)
	check(app.cell.reach==32,"planned stickout")
	check(app.cell.interference.get_child_count()==0,"planned clearance")
	app.choose_basis(false)
	app.select_next()
	check(app.selected==1 and app.state.text=="Candidate","alternative")
	app.fields.stick.text="28"
	app.read_values()
	check(app.state.text=="Hold for review","contact")
	app.fields.stick.text=""
	app.read_values()
	check(not app.cell.preview and app.play.disabled,"no stale playback")
	app.fields.depth.text=""
	app.read_values()
	app.select_next()
	check(app.invalid and app.selected==2,"next with a missing job dimension")
	app.fields.depth.text="18"
	app.select_tool(2)
	check(app.state.text=="Excluded","short flute")
	app.reset_example()
	app.change_mode(2)
	check(app.cell.camera.projection==Camera3D.PROJECTION_ORTHOGONAL,"section")
	app.toggle_play()
	check(app.running and app.cell.mode==1,"replay")
	for i in range(101):
		app.scrub(i/100.0)
		var cell=app.cell
		check(absf(cell.hand.position.distance_to(cell.link_b.position)-112)<0.01,"arm linkage")
		check(absf(cell.link_a.position.distance_to(cell.link_b.position)-119)<0.01,"arm base")
	check(app.cell.spindle.position.y==-18,"endpoint")
	for i in [0,1]:
		for h in range(19):
			var tool=app.tools[i].duplicate()
			tool.plan=tool.stick
			var job=app.job.duplicate()
			job.jaw=h
			job.plan_jaw=h
			var result=Tools.check(tool,job)
			check((result.state=="candidate")==(h<=(4 if i==0 else 12)),"minimum gap")
	check(Tools.parse_library({"data":[null,{},{"type":"probe"}]}).is_empty(),"unknown tools")
	app.import_tools(ProjectSettings.globalize_path("res://../examples/library.json"))
	check(app.tools.size()==2,"supports two straight mills")
	check(is_equal_approx(app.tools[1].d,9.525),"inches to millimetres")
	check(app.invalid and app.state.text=="Check inputs","missing setup measurements")
	check(not app.cell.preview,"import starts without demo measurements")
	app.fields.jaw.text="13"
	app.fields.stick.text="28"
	app.read_values()
	app.import_tools(ProjectSettings.globalize_path("res://../examples/library.json"))
	check(app.job.jaw==13 and app.fields.jaw.text.to_float()==13,"library change keeps local fixture values")
	check(app.fields.stick.text.is_empty() and app.invalid,"library change clears unconfirmed tool measurements")
	app.open_setup()
	var guide=app.setup
	guide.begin()
	guide.advance(1)
	check(guide.pages[1].visible and not guide.message.text.is_empty(),"blank machine cannot advance")
	var values={"mill":"Fixture lab","interface":"Example","x":"300","y":"150","z":"70","vise":"A","plan_jaw":"10","margin":"2"}
	for key in values:
		guide.values[key].text=values[key]
	guide.advance(1)
	check(guide.pages[2].visible,"machine to workholding")
	guide.values.margin.text="0"
	guide.advance(2)
	check(guide.pages[2].visible and not guide.message.text.is_empty(),"bad clearance blocked")
	guide.values.margin.text="2"
	guide.advance(2)
	check(guide.pages[3].visible,"workholding to tooling")
	guide.load_library(ProjectSettings.globalize_path("res://../examples/library.json"))
	check(guide.library_rows.size()==3 and guide.library_rows[2].is_empty(),"unsupported rows omitted")
	var unknown:Array=guide.library_rows.duplicate(true)
	unknown[0].geometry.erase("RE")
	unknown[0].geometry.erase("TA")
	var projected:=Shop.inventory({"data":unknown})
	check(not projected[0].geometry.has("TA") and not projected[0].geometry.has("RE"),"never invent zero tip geometry")
	var sample:=Tools.parse_library({"data":projected})
	check(sample[0].unverified and not sample[0].confirmed,"omissions are unresolved")
	app.apply_workshop({"machine":guide.collect(),"tools":sample,"count":3})
	app.switch_part(true)
	check(app.confirm_geometry.visible and app.state.text=="Check inputs","request row-specific confirmation")
	app.toggle_geometry()
	check(app.state.text=="Nominal fit" and not sample[1].confirmed,"confirmation only applies to this row")
	app.toggle_geometry()
	check(app.state.text=="Check inputs" and not sample[0].confirmed,"undo operator confirmation")
	app.import_tools(ProjectSettings.globalize_path("res://../examples/library.json"))
	check(app.case_mode and app.cell.mode==3 and app.evaluated.candidates==2,"re-import stays in enclosure")
	check(app.omissions.contains("unsupported tool type"),"why an entry is omitted")
	check(app.source.text.contains("1 skipped on import") and app.decision.text.contains("Size mismatch  0"),"import skips distinct from pocket exclusions")
	for size in [Vector2i(1024,680),Vector2i(1280,800),Vector2i(2560,1440)]:
		root.size=size
		await process_frame
		await process_frame
		check(app.get_rect().encloses(app.pocket_buttons[3].get_global_rect()),"pocket selection visible %s"%size)
		check(app.viewport_box.get_global_rect().end.x<=app.inspector.global_position.x,"enclosure inspector %s"%size)
	app.import_tools(ProjectSettings.globalize_path("res://../examples/pocket-review.json"))
	check(app.omitted==1 and app.omissions.contains("total length"),"reject impossible stickout")
	check(app.evaluated.candidates==1 and app.evaluated.unresolved==1 and app.evaluated.best==-1,"one nominal fit with no recommendation")
	check(app.state.text=="Check inputs" and app.confirm_geometry.visible,"unknown tip remains unresolved")
	app.select_next()
	check(app.state.text=="Excluded" and app.case_legend.text.contains("red"),"large cutter warning")
	app.select_next()
	check(app.state.text=="Nominal fit" and app.case_legend.text.contains("Gold"),"size comparison only")
	app.show_review()
	check(app.sheet_text.text.contains("Omitted source rows") and app.sheet_text.text.contains("total length"),"sheet explains import failure")
	app.sheet.hide()
	var special:Dictionary=unknown[0].duplicate(true)
	special.geometry.RE=null
	check(not Tools.exclude_reason(special).is_empty(),"malformed radius blocked")
	special.geometry.RE=0
	special.geometry.TA=5.0
	check(not Tools.exclude_reason(special).is_empty(),"nonzero taper blocked")
	special.geometry.TA=0
	special.geometry.LB=special.geometry.OAL
	check(Tools.exclude_reason(special).contains("total length"),"no holder engagement")
	var boundary:Dictionary=sample[1].duplicate()
	boundary.d=10.3
	check(app.cell.enclosure.assess(boundary).state=="exclude","no circular movement room")
	boundary.d=8
	boundary.flute=2.09
	check(app.cell.enclosure.assess(boundary).state=="exclude","flute too short for magnet pocket")
	boundary.flute=2.1
	boundary.plan=11.7
	check(app.cell.enclosure.assess(boundary).state=="missing","rim conflict remains unresolved")
	app.switch_part(false)
	var duplicate_rows:Array=guide.library_rows.duplicate(true)
	duplicate_rows[2]={"type":"drill","post-process":{"number":4}}
	var checked_rows:=Shop.inventory({"data":duplicate_rows})
	var conflicts:=Tools.parse_library({"data":checked_rows})
	check(conflicts[0].repeated and not conflicts[1].repeated,"duplicates include unsupported tools")
	check(Tools.check(conflicts[0],app.job).issue.begins_with("Duplicate"),"ambiguous number is flagged")
	guide.save_workshop()
	check(app.machine.get("mill")=="Fixture lab" and not guide.visible,"saved workshop loaded")
	check(app.job.jaw==null and app.job.plan_jaw==10 and app.job.margin==2,"no stale jaw measurement")
	check(not app.fields.margin.editable and not app.fields.plan_jaw.editable,"saved policy stays fixed")
	for key in ["jaw","stick","holder"]:
		app.fields[key].text={"jaw":"10","stick":"32","holder":"34"}[key]
	app.read_values()
	check(app.evaluated.best==0 and app.cell.preview,"fresh manual values")
	var small:Dictionary=app.machine.duplicate()
	for axis in ["x","y","z"]:
		small[axis]=1.0
		check(Tools.shortlist(app.tools,app.job,small).best==-1,"limited "+axis)
		small[axis]=app.machine[axis]
	small["z"]=NAN
	check(not Shop.valid_machine(small),"finite travel only")
	app.open_setup()
	check(guide.locals.size()==1,"local saved setup listed")
	var path:String=guide.locals[0].path
	var raw:=FileAccess.get_file_as_string(path)
	check(not raw.contains("description") and not raw.contains("stick") and not raw.contains("example.json"),"no saved extra data")
	guide.use_saved()
	check(app.job.jaw==null and not app.cell.preview and app.evaluated.best==-1,"reopening requires measurement")
	check(app.tools[0].stick==0 and app.tools[0].holder==0,"clean physical inventory")
	var other_path:=Shop.save(app.machine,guide.library_rows,base)
	check(not other_path.is_empty() and path!=other_path and Shop.saved(base).size()==2,"snapshots independent")
	var bad:=FileAccess.open(other_path,FileAccess.WRITE)
	bad.store_string('{"schema":"unknown"}')
	bad.close()
	check(Shop.restore(other_path).is_empty() and Shop.saved(base).size()==1,"unknown schema fails closed")
	for filename in [path,other_path,ProjectSettings.globalize_path(base)]:
		DirAccess.remove_absolute(filename)
	await check_step(app)
	await check_agent(app.part_view)
	await check_references(app)
	if "--step" in OS.get_cmdline_user_args():
		await check_impact(app)
	app.part_view.home.clear_history()
	print("Desktop checks: ",checks," / failures: ",failures)
	app.queue_free()
	await process_frame
	quit(1 if failures else 0)

func check_impact(app):
	var v=app.part_view
	var panel=v.reference.impact
	var home:="user://impact_test_%s_%s"%[Time.get_ticks_usec(),randi()]
	panel.base=home
	v.enter()
	v.pick_example(4)
	while v.reader.pid>0:
		await create_timer(0.05).timeout
	check(v.reference.report.is_visible_in_tree() and panel.result.get("affected")==[10.0,30.0],"repeat job from examples menu")
	v.reference.leave()
	var original:=ProjectSettings.globalize_path("res://../examples/repeat-job.json")
	var temp:=FileAccess.create_temp(FileAccess.WRITE,"impact-source-","json")
	var source:=temp.get_path_absolute()
	temp.store_buffer(FileAccess.get_file_as_bytes(original))
	temp.close()
	v.drop_files(PackedStringArray([source]))
	while v.reader.pid>0:
		await create_timer(0.05).timeout
	check(panel.visible and panel.demo.visible and panel.save.disabled,"fresh review "+v.message.text)
	if not panel.visible:
		return
	for size in [Vector2i(1024,680),Vector2i(1440,900)]:
		root.size=size
		await process_frame
		await process_frame
		check(app.get_rect().encloses(panel.get_global_rect()) and v.reference.body.size.x>300,"assembly form fits "+str(size))
	panel.demo.pressed.emit()
	panel.run.pressed.emit()
	while v.reader.pid>0:
		await create_timer(0.05).timeout
	check(panel.result.get("state")=="changed" and panel.result.affected==[10.0,30.0] and panel.result.practice,"exact active uses "+v.message.text)
	panel.save.pressed.emit()
	var path:String=panel.last_path
	check(not path.is_empty() and FileAccess.file_exists(path),"new local impact record "+v.message.text)
	panel.edits.observed.text="23.98"
	panel.edits.observed.text_changed.emit("23.98")
	check(panel.result.is_empty() and panel.save.disabled and not panel.confirmed,"editing invalidates comparison and link")
	panel.confirm.pressed.emit()
	panel.run.pressed.emit()
	while v.reader.pid>0:
		await create_timer(0.05).timeout
	check(panel.result.get("state")=="within","within comparison "+v.message.text)
	var f:=FileAccess.open(source,FileAccess.WRITE)
	f.store_string("{}")
	f.close()
	panel.save.pressed.emit()
	check(panel.result.is_empty() and panel.save.disabled and v.message.text.contains("changed"),"modified source cannot be saved as current")
	if not path.is_empty():
		v.import_part(path)
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		check(not panel.visible and v.reference.summary.text.contains("Historical") and v.reference.body.text.contains("Op 30"),"history opens as text only")
		DirAccess.remove_absolute(path)
		DirAccess.remove_absolute(ProjectSettings.globalize_path(home))
	if v.reference.visible:
		v.reference.leave()

func check_references(app):
	var v=app.part_view
	v.enter()
	v.sample()
	v.select(1)
	var c=v.cutters
	c.sample()
	c.load_doc({"data":[{"type":"drill"}]},"unsupported.json","file")
	v.planner.open()
	check(c.rejected and v.planner.generate.disabled,"rejecting a library blocks planning on previous sample")
	v.planner.leave()
	c.sample()
	check(not c.rejected,"explicit sample choice restores planning")
	var row=Shop.read_json("res://geometry/sample-library.json").data[0]
	for diameter in [16,18,24]:
		row.holder={"unit":"millimeters","segments":[{"height":26,"lower-diameter":diameter,"upper-diameter":diameter}]}
		c.load_doc({"data":[row]},"holder.json","file")
		v.planner.open()
		check(v.planner.generate.disabled==(diameter!=24),"holder must match job diameter "+str(diameter))
		v.planner.leave()
	c.sample()
	if "--step" not in OS.get_cmdline_user_args():
		return
	var ref=v.reference
	for name in ["camera-nest-mm.dxf","openpocket/openpocket-shell.stl","assembly-review.json","motion-library.json"]:
		var path:=ProjectSettings.globalize_path("res://../examples/"+name)
		v.file.file_selected.emit(path)
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		check(ref.visible and not v.columns.visible,"file preview "+name+" "+v.message.text)
		if not ref.visible:
			continue
		for size in [Vector2i(1024,680),Vector2i(1440,900)]:
			root.size=size
			await process_frame
			await process_frame
			check(app.get_rect().encloses(v.message.get_global_rect()),"preview fits "+name)
		if name.ends_with("dxf"):
			check(ref.lines.size()>24 and ref.drawing.visible,"DXF line and arc display")
		elif name.ends_with("stl"):
			check(ref.mesh.visible and ref.mesh.indices.size()==43688*3,"3D STL preview")
		elif name=="assembly-review.json":
			check(ref.body.text.contains("Setup 1    Op 10") and ref.body.text.contains("Ø16 max") and ref.body.text.contains("Ø24 max"),"document links and distinct holder envelopes")
		else:
			check(ref.body.text.contains("T23") and ref.apply_button.visible,"preview library details")
			ref.apply_button.pressed.emit()
			check(c.visible and c.source==name,"explicit comparison uses preview library")
			c.leave()
			continue
		var esc:=InputEventKey.new()
		esc.pressed=true
		esc.keycode=KEY_ESCAPE
		app._unhandled_key_input(esc)
		check(not ref.visible and v.selected==1 and v.columns.visible,"back restores inspection")

func check_project(app):
	var v=app.part_view
	var s=v.suite
	var r=s.review
	var key:=InputEventKey.new()
	key.pressed=true
	key.keycode=KEY_G
	v.sample()
	v.canvas.sidebar.pressed.emit()
	await process_frame
	check(s.visible and s.links.plan.visible and not s.links.plan.disabled,"project navigator opens")
	app._unhandled_key_input(key)
	await process_frame
	check(r.sheet.visible and r.rows.item_count==10 and r.sheet.pins.size()==10 and v.selected==1,"opening drawing retains selection")
	check(r.sheet.drawing_lines[0].size()==v.part.edges.size() and r.summary.text.contains("108 × 70 × 16 mm"),"project both edge views")
	r.datum.pressed.emit()
	r.sheet.picked.emit(2)
	check(r.spacing.text.contains("74 mm") and v.selected==2 and r.setup.visible,"measure between slot openings")
	r.units.pressed.emit()
	check(r.spacing.text.contains("2.9134 in") and r.summary.text.contains("4.252") and v.part.size[0]==108,"inch display leaves geometry unchanged")
	r.units.pressed.emit()
	var page:String=r.html()
	check(page.contains("<svg") and page.contains("74 mm") and page.contains("Slot 2") and not page.contains("/Users/"),"export dimensions and coverage together")
	key.keycode=KEY_A
	app._unhandled_key_input(key)
	check(r.visible and not r.sheet.visible and r.reports.size()==10 and r.reports[1].names.size()==2 and r.reports[5].names.is_empty(),"all-feature +Z screening preserves side-hole uncertainty")
	var alt:Dictionary=JSON.parse_string(FileAccess.get_file_as_string(v.CLAMP)).demo.library
	v.cutters.import_json(ProjectSettings.globalize_path("res://../examples/motion-library.json"))
	check(v.cutters.mode=="file" and s.links.diff.visible and r.reports[2].names.size()==2,"open another tool library with retained feature")
	alt.data[0].geometry.LB=21
	v.cutters.load_doc(alt,"</title><script>.json","file")
	check("\n".join(r.changes).contains("projection   18 → 21 mm") and not r.html().contains("<script>"),"library delta and escaped title")
	r.saved=r.html()
	v.cutters.load_doc({},"broken.json","file")
	check(r.html().is_empty() and r.saved.is_empty() and r.save.disabled,"bad library blocks stale export")
	v.cutters.sample()
	r.pick(1)
	r.compare.pressed.emit()
	check(v.cutters.visible and not r.visible and v.selected==1,"compare the selected feature")
	v.cutters.plan_button.pressed.emit()
	v.planner.edits.floor.text="0.35"
	s.links.drawing.pressed.emit()
	s.links.plan.pressed.emit()
	check(v.planner.visible and v.planner.edits.floor.text=="0.35","draft preserved within the same slot")
	v.planner.edits.floor.text="0.25"
	v.planner.run()
	check(v.motion.visible and s.last_run.contains("T23") and s.last_run.contains("7 moves"),"slot check becomes review evidence")
	for bounds in [Vector2i(1024,680),Vector2i(1487,1058),Vector2i(2560,1440)]:
		root.size=bounds
		await process_frame
		await process_frame
		check(v.scene.size.x>0 and v.canvas.dock.size.x<=v.scene.size.x,"project playback controls fit %s"%bounds)
		check(app.get_rect().encloses(s.engine.get_global_rect()),"reader help fits %s"%bounds)
	s.links.drawing.pressed.emit()
	check(r.html().contains("Last slot simulation") and v.selected==1,"part review includes latest checked slot")
	s.links.replay.pressed.emit()
	check(v.motion.visible and v.motion.playing,"return to previous simulation from drawing")
	s.links.model.pressed.emit()
	s.links.coverage.pressed.emit()
	v.cutters.import_json(ProjectSettings.globalize_path("res://../examples/motion-library.json"))
	check(s.last_run.is_empty() and s.last_motion.is_empty(),"new library clears past path")
	v.cutters.sample()
	s.links.model.pressed.emit()
	s.toggle()
	v.cutters.mode="auto"
	v.sample()
	check(not r.visible and not s.visible and v.canvas.card.visible,"return to concept canvas")
	v.select(9)
	var fewer:Dictionary=v.part.duplicate()
	fewer.features=v.part.features.slice(0,1)
	v.display(fewer,"fewer.step")
	check(v.selected==0 and s.links.plan.disabled,"changing parts discards an out-of-range feature before project refresh")
	v.sample()

func check_home(app):
	var v=app.part_view
	var h=v.home
	var p=h.plate
	for i in h.examples.size():
		var tile=h.examples[i].get_parent().get_parent()
		check(tile.get_child_count()==2 and tile.get_child(1).text==["Sensor plate","Bridge","Island pocket"][i],"Home example shows only thumbnail and name")
	for windows in [true,false]:
		var folder:=OS.get_user_data_dir().path_join("qa-install-%s"%Time.get_ticks_usec())
		var python:=folder.path_join("Scripts/python.exe" if windows else "bin/python")
		var metadata:=folder.path_join("Lib" if windows else "lib/python3.9").path_join("site-packages/cadquery_ocp-7.7.2.dist-info/RECORD")
		DirAccess.make_dir_recursive_absolute(python.get_base_dir())
		FileAccess.open(python,FileAccess.WRITE).close()
		check(v.reader.reader_path(folder,windows).is_empty(),"interrupted install cannot enable reader")
		DirAccess.make_dir_recursive_absolute(metadata.get_base_dir())
		FileAccess.open(metadata,FileAccess.WRITE).close()
		check(v.reader.reader_path(folder,windows)==python,"installed reader path")
		for path in [metadata,python]:
			while path!=folder:
				DirAccess.remove_absolute(path)
				path=path.get_base_dir()
		DirAccess.remove_absolute(folder)
	var logo:Image=v.canvas.home.icon.get_image()
	check(logo.get_pixel(logo.get_width()/2,logo.get_height()/2).a==0.0 and logo.get_pixel(55,55).a==0.0,"toolbar cutter has open center and transparent background")
	var key:=InputEventKey.new()
	key.pressed=true
	key.meta_pressed=OS.get_name()=="macOS"
	key.ctrl_pressed=not key.meta_pressed
	key.keycode=KEY_N
	for window_size in [Vector2i(1024,680),Vector2i(1487,1058)]:
		root.size=window_size
		await process_frame
		await process_frame
		check(h.empty.visible and h.drop.is_visible_in_tree(),"no recent files at first launch")
		for b in [h.new_button,h.open_button,h.examples[0],h.examples[2],h.setup]:
			check(app.get_rect().encloses(b.get_global_rect()),"Home controls fit %s"%window_size)
		app._unhandled_key_input(key)
		await process_frame
		check(p.visible and p.edits[0].has_focus() and not p.slotted,"keyboard New opens focused blank")
		p.choices[1].pressed.emit()
		p.edits[0].text="120"
		p.update()
		await process_frame
		await process_frame
		check(app.get_rect().encloses(p.save.get_global_rect()),"New fits %s"%window_size)
		check(p.slot.visible and not p.save.disabled and p.dimensions[0]==120,"live slot preview")
		p.edits[5].text="14"
		p.update()
		check(p.save.disabled and not p.base.visible and p.hint.text.contains("below"),"reject a through slot")
		p.reset.pressed.emit()
		check(not p.save.disabled and p.base.visible,"restore valid dimensions")
		p.back.pressed.emit()
		check(h.page.visible and v.part.is_empty(),"Cancel without creating a sample")
	var missing:=OS.get_user_data_dir().path_join("qa-missing-%s.step"%Time.get_ticks_usec())
	h.remember(missing)
	h.pin_file(missing)
	for i in 12:
		h.remember(missing.get_basename()+str(i)+".step")
	h.load_history()
	await process_frame
	check(h.recent.size()==10 and h.recent[0].pinned and h.recent[0].path==missing,"bounded persistent pins")
	h.list.get_child(0).get_child(0).pressed.emit()
	check(h.note.text.contains("Could not find") and v.part.is_empty(),"missing recent stays home")
	h.remove_file(missing)
	await process_frame
	check(h.recent.size()==9 and h.recent[0].path!=missing,"remove recent")
	h.clear.pressed.emit()
	check(h.empty.visible and not FileAccess.file_exists(h.history_path),"clear saved paths")
	v.drop_files(PackedStringArray([missing,missing]))
	check(h.note.text.contains("one file") and v.part.is_empty(),"reject multiple drops on Home")
	if "--step" in OS.get_cmdline_user_args():
		var path:=ProjectSettings.globalize_path("res://../examples/camera-nest-mm.dxf")
		v.drop_files(PackedStringArray([path]))
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		check(v.reference.visible and v.part.is_empty() and not h.visible,"first file can be a DXF")
		v.reference.leave()
		check(h.visible and h.resume.visible==false and h.recent.size()==1,"reference alone returns Home")
		h.clear_history()
		path=ProjectSettings.globalize_path("res://../examples/sensor-plate.step")
		h.load_file(path)
		while v.reader.pid>0:
			await create_timer(0.05).timeout
		var project=v.suite
		var digest:=FileAccess.get_sha256(path)
		check(project.visible and project.links.properties.visible and v.canvas.dismissed,"disk part opens in Project without preselection")
		check(not project.links.tool.visible and not project.examples_label.visible and not project.links.plate.visible and not project.links.practice.visible and not project.links.islands.visible,"no exercises in disk project")
		check(v.canvas.file_menu.get_popup().get_item_index(23)>=0 and v.canvas.file_menu.get_popup().get_item_index(1)<0,"disk document menu is project only")
		project.links.properties.pressed.emit()
		var facts:String=project.properties.dialog_text
		check(facts.contains(digest) and facts.contains(v.dims(v.part.size)) and facts.contains(v.mm(v.part.volume)) and not facts.contains(path.get_base_dir()),"dimensions, volume and source fingerprint without private path")
		project.properties.hide()
		project.links.drawing.pressed.emit()
		check(project.review.html().contains(digest) and not project.review.html().contains(path.get_base_dir()),"review identifies imported STEP bytes")
		project.inspect()
		v.select(1)
		check(project.links.plan.visible and not project.links.plan.disabled,"slot setup follows actual feature")
		v.canvas.home.pressed.emit()
		h.clear_history()
	h.examples[0].pressed.emit()
	check(v.suite.part_details().is_empty() and not v.suite.links.properties.visible and v.suite.examples_label.visible,"bundled document clears disk details")
	check(v.suite.visible and v.canvas.dismissed and not v.motion.visible,"sensor plate opens in Project without a popover")
	v.canvas.demo_button.pressed.emit()
	check(v.motion.visible and v.scene.contact and v.motion.index==2 and v.motion.choices.pair.x>=0,"Project shows first holder contact")
	v.canvas.home.pressed.emit()
	v.home.examples[1].pressed.emit()
	check(v.visible and v.title.text.contains("Bridge"),"explicit Bridge")
	v.canvas.home.pressed.emit()
	check(h.visible and h.resume.visible and not v.visible,"logo returns Home")
	h.load_file(missing)
	h.resume.pressed.emit()
	check(v.visible and v.title.text.contains("Bridge"),"failed Open preserves last part")
	app._unhandled_key_input(key)
	p.back.pressed.emit()
	check(v.visible and v.title.text.contains("Bridge"),"cancel New preserves last part")
	v.canvas.home.pressed.emit()

func check_canvas(app):
	var v=app.part_view
	var c=v.canvas
	var scene=v.scene
	for size in [Vector2i(1024,680),Vector2i(1487,1058),Vector2i(2560,1440)]:
		root.size=size
		v.sample()
		await process_frame
		await process_frame
		check(not c.panel.visible and not c.footer.visible and c.card.is_visible_in_tree(),"unobstructed canvas %s"%size)
		check(c.heading.text=="Slot 1" and c.facts[0][1].text=="32 × 8 mm" and c.facts[1][1].text=="7 mm","slot evidence")
		for id in [1,2,0,5]:
			v.select(id)
			await process_frame
			await process_frame
			check(app.get_rect().encloses(c.card.get_global_rect()),"popover fits %s %d %s %s"%[size,id,c.card.get_global_rect(),app.get_rect()])
			check(not c.card.get_rect().has_point(c.location),"leader outside panel")
			check(not c.card.get_global_rect().intersects(c.modes[0].get_global_rect()),"dock clear")
		v.select(1)
		c.action.pressed.emit()
		await process_frame
		check(v.cutters.is_visible_in_tree() and not c.card.visible and v.cutters.spec.limit==8,"popover compares chosen slot")
		c.toggle_inspector()
		check(c.card.visible and v.selected==1,"return to same selection")
		c.modes[1].pressed.emit()
		check(scene.orbit_only,"orbit mode")
		c.modes[0].pressed.emit()
		scene.missed.emit()
		check(not c.card.visible and not scene.orbit_only,"dismiss without leaving")
		v.pick(int(v.part.features[2].faces[0]))
		check(c.heading.text=="Slot 2" and c.card.visible,"reselect opposite slot")
		c.views.get_popup().id_pressed.emit(2)
		check(scene.elevation==0.0,"front menu preset")
		c.options.get_popup().id_pressed.emit(3)
		check(not scene.lines.visible,"toggle edges from Mac menu")
		c.options.get_popup().id_pressed.emit(3)
		scene.preset(1)
		var pt:Vector2=scene.camera.unproject_position(scene.target)
		scene.zoom_at(pt,0.85)
		check(scene.camera.unproject_position(scene.target).distance_to(pt)<0.5,"trackpad anchored zoom")
	v.sample()

func check_step(app):
	var view=app.part_view
	view.enter()
	await process_frame
	await process_frame
	check(view.visible and not app.workbench.visible,"separate STEP inspection workspace")
	check(view.part.features.size()==10 and view.items.item_count==10,"all sample features")
	view.canvas.toggle_inspector()
	view.select(0)
	check(view.heading.text=="Pocket 1" and view.measurements.text.contains("48 × 38"),"pocket dimensions")
	await check_adaptive_selection(app,view)
	var key:=InputEventKey.new()
	key.pressed=true
	key.keycode=KEY_2
	app._unhandled_key_input(key)
	for dimensions in [Vector2i(1024,680),Vector2i(1440,900),Vector2i(2560,1440)]:
		root.size=dimensions
		await process_frame
		await process_frame
		check(app.get_rect().encloses(view.items.get_global_rect()),"STEP list fits %s"%dimensions)
		check(app.get_rect().encloses(view.message.get_global_rect()),"STEP message fits %s"%dimensions)
		var pixel:Vector2=view.scene.camera.unproject_position(view.scene.local_point([-37,0,9]))
		var face:int=view.scene.face_at(pixel)
		check(view.lookup.get(face,-1)==1,"pick left slot in top view %s"%dimensions)
		if face>=0:
			view.pick(face)
			check(view.heading.text=="Slot 1" and view.measurements.text.contains("32 × 8"),"slot selection")
		check(view.scene.face_at(view.scene.camera.unproject_position(view.scene.local_point([45,26,0])))==-1,"open hole center is empty")
	key.keycode=KEY_D
	app._unhandled_key_input(key)
	check(view.scene.zoom<1,"focus selection")
	key.keycode=KEY_F
	app._unhandled_key_input(key)
	check(view.scene.zoom==1,"restore fit")
	view.select(5)
	check(view.note.text.contains("Off the top") and view.note.text.contains("3×"),"access notes")
	view.show_list(true)
	check(view.items.item_count==view.part.faces.size() and view.measurements.text.contains("mm²"),"individual B-rep faces")
	view.show_list(false)
	view.drop_files(PackedStringArray(["a.step","b.stp"]))
	check(view.message.text.contains("single") and view.part.features.size()==10,"multiple drop rejected")
	view.import_part("relative.step")
	check(view.message.text.contains("Still showing") and not view.cancel.visible,"failed import preserves sample")
	view.bridge()
	check(view.part.features.size()==1 and view.note.text.contains("10 mm beyond"),"bridge obstruction shown")
	check(view.scene.obstruction.hit[2]==30 and not view.scene.caption.is_empty(),"red probe hit endpoint")
	view.sample()
	view.select(0)
	check(view.scene.obstruction.is_empty() and view.note.text.contains("unverified"),"sample removes old warning")
	await check_cutters(app,view)
	await check_islands(app,view)
	await check_motion(app,view)
	if "--step" in OS.get_cmdline_user_args():
		var path:=ProjectSettings.globalize_path("res://../examples/openpocket/openpocket-shell.step")
		view.drop_files(PackedStringArray([path]))
		check(view.reader.pid>0 and view.cancel.visible,"starts STEP worker")
		var temporary:String=view.reader.output
		var worker_path:String=view.reader.worker_file.get_path_absolute()
		check(not worker_path.is_empty() and FileAccess.file_exists(worker_path),"temporary reader staged for worker")
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(view.title.text=="openpocket-shell.step","load shell from STEP "+view.message.text)
		check(view.part.faces.size()>500 and view.measurements.text.contains("10.3"),"actual shell geometry loaded")
		var panel=view.cutters
		panel.open()
		check(panel.result.matches==1 and panel.result.review==1 and panel.result.excluded==1,"live STEP paired with Fusion review library")
		check(is_equal_approx(panel.spec.reach,11.7) and is_equal_approx(panel.spec.limit,10.3),"shell reach includes the raised rim")
		check(panel.identify.text.contains("T23") and panel.skipped==1,"T23 is the only size match on the shell")
		panel.measured.text="11"
		panel.measured.text_changed.emit("11")
		check(panel.result.matches==0 and panel.explanation.text.contains("part top"),"short measured stickout held")
		view.select(1)
		check(panel.measured.text=="11" and panel.identify.text.contains("T23"),"measurement follows row across features")
		panel.select(0)
		check(panel.measured.text=="" and panel.identify.text.contains("T21"),"measurement not inherited by another row")
		panel.import_json(ProjectSettings.globalize_path("res://../examples/pocket-review.json"))
		check(panel.result.matches==1 and panel.measured.text=="","replacing library clears measurements")
		view.select(4)
		check(panel.result.matches==0,"small bore clears previous matches")
		view.select(9)
		check(panel.result.matches==0 and view.scene.cutter_diameter==0,"ambiguous segment has no ring or match")
		panel.leave()
		check(not temporary.is_empty() and not FileAccess.file_exists(temporary),"temporary result removed")
		check(not FileAccess.file_exists(worker_path),"temporary reader removed")
		view.import_part(ProjectSettings.globalize_path("res://../examples/rptu/7.step"))
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(view.part.features.size()==1 and view.measurements.text.contains("8.5797"),"live freeform pocket and measured floor gap")
		var prior_size:=root.size
		view.canvas.toggle_inspector()
		root.size=Vector2i(1024,680)
		await process_frame
		await process_frame
		var sheet=view.measurements
		check(sheet.model.facts.size()==6 and sheet.facts.size()>=6 and sheet.facts[5][2].is_visible_in_tree() and sheet.facts[5][2].text.contains("8.5797"),"sixth measurement visible for rounded island pocket")
		check(app.get_rect().encloses(view.compare.get_global_rect()) and view.items.size.y>50,"island pocket still fits compact layout")
		root.size=prior_size
		panel.open()
		check(is_equal_approx(panel.spec.limit,6) and panel.result.matches==0,"R3 corner limits island pocket before gap")
		panel.leave()
		view.import_part(path)
		view.stop()
		check(view.reader.pid<0 and view.reader.worker_file==null and not view.cancel.visible,"cancel keeps loaded model")
	await check_planner(app,view)
	key.keycode=KEY_ESCAPE
	app._unhandled_key_input(key)
	check(not view.canvas.card.visible,"Esc closes selection")
	view.canvas.context_action(4)
	check(app.workbench.visible and not view.visible,"exit STEP inspection")

func check_adaptive_selection(app,view):
	var sheet=view.measurements
	check(sheet.model.diagram=="projection" and not sheet.projection.is_empty(),"pocket projection from the floor triangles")
	check(sheet.text.contains("Corner radius") and sheet.actions[0].text=="View floor","rounded pocket capabilities")
	view.select(1)
	check(sheet.text.contains("Centreline    24 mm") and sheet.model.group==[1,2],"repeated slots and actual centre length")
	check(view.plan_button.visible and not sheet.text.contains("Corner radius"),"slot replaces pocket fields")
	sheet.actions[0].pressed.emit()
	check(view.scene.track.size()==1 and view.scene.elevation>1.5 and sheet.toggled=="track","centreline overlay in plan view")
	sheet.actions[1].pressed.emit()
	check(view.scene.track.is_empty() and sheet.toggled=="group" and view.scene.caption.contains("matching"),"group replaces single track")
	view.select(3)
	check(sheet.model.diagram=="bore" and sheet.projection.is_empty() and not view.plan_button.visible,"blind hole generates a section")
	check(sheet.model.group.size()==2 and sheet.toggled.is_empty(),"blind and through groups separated")
	view.select(5)
	sheet.perform(0)
	check(view.scene.camera.basis.z.dot(Vector3.BACK)>0.99,"side bore uses its own opening direction")
	view.select(6)
	check(sheet.actions[0].text=="Opposite end" and sheet.model.group.size()==4,"through bore navigation")
	var opening:Vector3=view.scene.target
	sheet.actions[0].pressed.emit()
	check(view.scene.elevation< -1.5 and is_equal_approx(view.scene.target.distance_to(opening)*view.scene.diagonal,16),"flip to measured far end")
	sheet.actions[0].pressed.emit()
	check(sheet.toggled.is_empty() and view.scene.target.is_equal_approx(opening),"restore near opening")
	view.show_list(true,int(view.part.features[1].faces[0]))
	check(sheet.model.diagram=="projection" and sheet.actions[1].text=="Open feature" and not view.compare.visible,"face-specific actions")
	sheet.perform(0)
	check(view.scene.elevation>1.5,"look along measured face normal")
	sheet.perform(1)
	check(not view.surfaces and view.selected==1 and view.plan_button.visible,"return to owner of planar face")
	view.bridge()
	check(sheet.actions[0].text=="View block","obstruction takes priority over generic view")
	sheet.perform(0)
	check(not view.scene.obstruction.is_empty() and view.scene.elevation==0,"view blocked approach from the side")
	view.islands()
	check(sheet.actions[0].text=="View gap" and sheet.text.contains("Floor gap") and not sheet.text.contains("Axis"),"islands supply gap facts")
	sheet.perform(0)
	check(not view.scene.floor_gap.is_empty() and view.scene.focus.is_equal_approx(view.scene.target),"focus on measured gap")
	view.sample()
	view.canvas.toggle_inspector()
	for size in [Vector2i(1024,680),Vector2i(1440,900),Vector2i(2560,1440)]:
		root.size=size
		for i in [0,1,5,6]:
			view.select(i)
			await process_frame
			await process_frame
			check(app.get_rect().encloses(sheet.get_global_rect()) and view.items.size.y>50,"feature sheet fits %s / %d"%[size,i])
			check(app.get_rect().encloses(view.message.get_global_rect()),"adaptive status fits")
	view.select(0)

func check_planner(app,view):
	var p=view.planner
	var m=view.motion
	view.sample()
	view.select(0)
	view.cutters.sample()
	var key:=InputEventKey.new()
	key.pressed=true
	key.keycode=KEY_P
	app._unhandled_key_input(key)
	check(not p.visible and not view.plan_button.visible,"no slot path for a pocket")
	view.select(1)
	app._unhandled_key_input(key)
	check(p.visible and not view.inspector.visible and not p.generate.disabled,"open slot planner "+p.holder.text)
	check(p.request().tool.number==23,"preselect eligible sample cutter")
	for size in [Vector2i(1024,680),Vector2i(1440,900),Vector2i(2560,1440)]:
		root.size=size
		await process_frame
		await process_frame
		for control in [p.rows,p.fixture,p.generate,view.message]:
			check(app.get_rect().encloses(control.get_global_rect()),"slot setup fits %s"%size)
	p.box_button.pressed.emit()
	check(p.preview.bounds==[-46.0,-1.0,16.0,-43.0,1.0,32.0] and p.request().fixtures.size()==1,"live box beside selected slot "+p.fixture.text)
	view.scene.preset(1)
	await process_frame
	var down:=InputEventMouseButton.new()
	down.button_index=MOUSE_BUTTON_LEFT
	down.pressed=true
	var camera:Camera3D=view.scene.camera
	down.position=camera.unproject_position(view.scene.local_point([-44.5,0,32]))
	view.scene._gui_input(down)
	var drag:=InputEventMouseMotion.new()
	drag.button_mask=MOUSE_BUTTON_MASK_LEFT
	drag.position=camera.unproject_position(view.scene.local_point([-52.5,3,32]))
	view.scene._gui_input(drag)
	down.pressed=false
	view.scene._gui_input(down)
	check(p.preview.bounds==[-54.0,2.0,16.0,-51.0,4.0,32.0] and not p.preview.dragging,"XY drag keeps height and spans "+p.fixture.text)
	check(p.request().fixtures[0].bounds==p.preview.bounds,"visible box matches solver input")
	p.fixture.text="-46,-1,15,-43,1,32"
	p.refresh()
	check(p.generate.disabled and p.preview.bounds.is_empty() and p.holder.text.contains("overlaps"),"stock overlap clears stale preview")
	p.fixture.text="1,2,3"
	check(p.request().has("error"),"incomplete box rejected")
	p.fixture.text=""
	p.edits.floor.text="0"
	check(p.request().has("error"),"no finish contact")
	p.edits.floor.text="0.25"
	p.edits.stepdown.text="0.02"
	check(p.request().has("error"),"bounded layer count")
	p.edits.stepdown.text="2.5"
	p.refresh()
	p.generate.pressed.emit()
	check(view.reader.pid<0 and m.visible and view.part.has("plan"),"bundled slot offline preview "+view.message.text)
	if not view.part.has("plan"):
		view.stop()
		view.sample()
		return
	check(view.part.plan.verified_layers==3 and m.rows.item_count==7 and view.scene.track.size()==7,"three checked depth passes and retract")
	check(m.copy_job.visible and m.summary.text.contains("Roughing") and m.plan_info.text.contains("0.25"),"remaining material shown")
	check(JSON.parse_string(view.part.plan.job).moves.size()==7 and m.report.moves.back().hit==null,"copyable simulated job")
	check(view.part.cached_plan and m.transport.visible and p.preview.group.get_child_count()==0,"bundled source and no duplicate fixture")
	m.select(1)
	check(m.state==2 and m.pose.text.contains("13.75"),"scrub to first layer")
	m.inspect()
	check(view.selected==1 and view.scene.track.is_empty(),"return to correct slot and remove track")
	view.select(2)
	view.cutters.open()
	view.cutters.select(0)
	view.cutters.plan_button.pressed.emit()
	check(p.visible and p.slot==2 and not view.cutters.visible,"carry selected tool to opposite slot")
	if "--step" in OS.get_cmdline_user_args():
		p.toggle_box()
		check(p.fixture.text=="43,-1,16,46,1,32","fixture placed on other slot")
		p.run()
		check(view.reader.pid>0,"custom fixture runs actual sweep "+p.holder.text)
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(m.visible and view.scene.contact and m.summary.text.contains("Extra fixture") and not m.copy_job.visible,"fixture blocks copy "+view.message.text)
		if m.visible:
			m.revise.pressed.emit()
			check(p.visible and not m.transport.visible and not p.preview.bounds.is_empty(),"replan keeps added fixture")
			p.fixture.text="51,-1,16,54,1,32"
			p.refresh()
			p.run()
			while view.reader.pid>0:
				await create_timer(0.05).timeout
			check(m.visible and not view.part.get("cached_plan",true) and not view.scene.contact and m.copy_job.visible,"moving fixture reruns solver and restores copy "+view.message.text)
		var path:=ProjectSettings.globalize_path("res://../examples/sensor-plate.step")
		view.import_part(path)
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		view.select(1)
		p.open()
		p.edits.stepdown.text="4"
		p.run()
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(m.visible and view.part.has("plan") and view.part.plan.layers==2,"plan against disk bytes "+view.message.text)
		if m.visible:
			view.drop_files(PackedStringArray([ProjectSettings.globalize_path("res://../examples/motion-library.json")]))
			while view.reader.pid>0:
				await create_timer(0.05).timeout
			check(m.choices.results.size()==3 and m.report.moves.size()==5 and not m.job_bar.visible,"compare on generated path "+view.message.text)
			m.choices.leave()
			check(m.job_bar.visible and m.copy_job.visible,"restore generated result")
	else:
		key.keycode=KEY_ESCAPE
		app._unhandled_key_input(key)
		check(not p.visible and view.inspector.visible,"escape from planner")
	view.sample()

func check_motion(app,view):
	view.sample()
	var shortcut:=InputEventKey.new()
	shortcut.pressed=true
	shortcut.keycode=KEY_T
	app._unhandled_key_input(shortcut)
	var choices=view.motion.choices
	check(choices.visible and choices.compare.has_focus() and choices.selected==2 and view.scene.contact,"T opens holder contact with keyboard focus")
	var camera:Transform3D=view.scene.camera.transform
	var point:Vector3=view.motion.tool.position
	var pose:String=view.motion.pose.text
	check(choices.compare.text.contains("+6 mm") and pose.contains("42.8%"),"show projection change and contact fraction")
	app._unhandled_key_input(shortcut)
	check(choices.selected==0 and not view.scene.contact and view.motion.pose.text==pose and point==view.motion.tool.position,"identical pose on completed tool")
	check(camera==view.scene.camera.transform and view.motion.state==1,"same camera and stock at contact")
	view.motion.select(3)
	choices.compare.pressed.emit()
	check(view.scene.contact and point==view.motion.tool.position,"return to first contact after scrubbing")
	var report:String=choices.render_pair()
	check(report.contains("T23") and report.contains("T27") and report.contains("42.8%") and report.contains("8.9344, 26, 17") and report.contains("1, 35, 39") and report.contains("unchecked") and report.contains("<svg"),"offline report reproduces witness and scope")
	choices.source="/private/secret/<svg onload=x>.json"
	var escaped:String=choices.render_pair()
	check(escaped.contains("&lt;svg onload=x&gt;") and not escaped.contains("/private") and not escaped.contains("<svg onload") and not escaped.contains("<script"),"escape library names and hide paths")
	var path:=OS.get_user_data_dir().path_join("comparison-%s.html"%Time.get_ticks_usec())
	choices.snapshot=report
	choices.handoff.canceled.emit()
	choices.write_snapshot(path)
	check(not FileAccess.file_exists(path),"cancelled export discarded")
	choices.snapshot=report
	choices.write_snapshot(path)
	choices.snapshot=escaped
	choices.write_snapshot(path)
	check(FileAccess.get_file_as_string(path)==report,"historical snapshot saved without overwrite")
	DirAccess.remove_absolute(path)
	var changed:Dictionary=choices.results[0].duplicate(true)
	changed.moves[2].end[0]+=1
	check(not choices.Pair.matches(choices.results[2],changed),"mismatched path blocked")
	choices.snapshot=report
	view.sample()
	choices.write_snapshot(path)
	check(not FileAccess.file_exists(path) and choices.render_pair().is_empty(),"changed part invalidates export")
	view.canvas.demo_button.pressed.emit()
	check(view.scene.contact and choices.selected==2,"one click tool check")
	view.clamp_example()
	var panel=view.motion
	var key:=InputEventKey.new()
	key.pressed=true
	check(panel.visible and not view.inspector.visible and not view.cutters.visible,"motion panel")
	check(panel.rows.item_count==3 and panel.index==2 and view.scene.contact,"stop at first conflict")
	check(panel.summary.text.contains("Holder") and panel.summary.text.contains("Side clamp"),"identify holder and clamp")
	check(panel.state==1 and panel.billet.get_child_count()==1 and not view.scene.body.visible,"cut stock replaces target")
	check(panel.tool.get_child_count()==3 and view.scene.trajectory.size()==2,"tool assembly and path")
	check(view.scene.target.is_equal_approx(view.scene.local_point([1,35,39])),"contact marked on fixture")
	for dimensions in [Vector2i(1024,680),Vector2i(1440,900),Vector2i(2560,1440)]:
		root.size=dimensions
		await process_frame
		await process_frame
		for control in [panel.rows,panel.play,panel.pose,panel.removal,panel.transport,panel.slider,view.message,view.controls.back()]:
			check(app.get_rect().encloses(control.get_global_rect()),"motion controls fit %s"%dimensions)
		check(Rect2(Vector2.ZERO,view.scene.size).has_point(view.scene.camera.unproject_position(view.scene.target)),"contact in view")
	var tip:Vector3=panel.tool.position
	panel.slider.value=1500
	check(panel.index==1 and is_equal_approx(panel.progress,0.5) and not view.scene.contact,"scrub across move boundary")
	panel.slider.value=panel.slider.max_value
	check(panel.index==2 and view.scene.contact and panel.tool.position.is_equal_approx(tip) and panel.slider.value<2500,"unchecked tail snaps to witness")
	panel.slider.value=1000
	check(panel.index==0 and panel.progress==1.0 and panel.state==1,"exact move end commits stock")
	panel.slider.value=3000
	panel.projections[1].pressed.emit()
	check(panel.rows.item_count==4 and not view.scene.contact and panel.report.tool.projection==24,"comparison completes")
	check(tip.is_equal_approx(panel.tool.position),"comparison holds tip position")
	panel.select(3)
	check(panel.state==2 and panel.removal.text.contains("3888"),"both stock cuts committed")
	panel.choose(0)
	check(panel.index==2 and view.scene.contact,"switch to shorter path clamps to first contact")
	key.keycode=KEY_R
	app._unhandled_key_input(key)
	check(panel.playing and panel.index==0 and panel.state==0 and not view.scene.contact,"replay resets stock")
	for i in 20:
		if panel.playing:
			panel._process(0.5)
	check(not panel.playing and view.scene.contact and panel.state==1,"replay ends at conflict")
	panel.slider.value=500
	check(not panel.playing and not view.scene.contact and panel.tool.position.distance_to(tip)>0.01,"scrub without stale contact")
	panel.stock_button.pressed.emit()
	check(view.scene.body.visible and not panel.billet.visible,"show finished STEP")
	key.keycode=KEY_C
	app._unhandled_key_input(key)
	check(not view.cutters.visible,"no stale cutter selection")
	await check_choices(app,view)
	key.keycode=KEY_ESCAPE
	app._unhandled_key_input(key)
	check(view.inspector.visible and not panel.visible and view.scene.trajectory.is_empty(),"exit replay")
	check(view.items.item_count==10 and view.scene.body.visible and view.scene.lines.visible,"underlying STEP restored")
	if "--step" in OS.get_cmdline_user_args():
		view.drop_files(PackedStringArray([ProjectSettings.globalize_path("res://../examples/clamp.qsweep")]))
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(view.title.text=="clamp.qsweep" and view.scene.contact,"live sweep import "+view.message.text)
		var lib_path:=ProjectSettings.globalize_path("res://../examples/motion-library.json")
		view.drop_files(PackedStringArray([lib_path]))
		check(view.reader.pid>0 and view.cancel.visible,"start disk tool comparison")
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(panel.choices.visible and panel.choices.results.size()==3 and panel.report.tool.projection==24,"file + library "+view.message.text)
		check(panel.choices.render_pair().contains("Local calculation") and panel.choices.pair.x>=0,"disk comparison has a matched pair")
		var edited_library:Dictionary=JSON.parse_string(FileAccess.get_file_as_string(lib_path))
		edited_library.data[0].geometry.LB=24
		edited_library.data[1].geometry.LB=18
		panel.choices.load_doc(edited_library,"swapped.json")
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		var c=panel.choices
		check(c.source=="swapped.json" and c.pair.y>=0 and c.rows.get_item_metadata(c.pair.y)==23 and c.rows.get_item_metadata(c.pair.x)==27,"swapping projections reverses result "+view.message.text)
		view.drop_files(PackedStringArray([lib_path]))
		view.stop()
		check(c.render_pair().is_empty(),"cancelled check blocks stale pair export")
		check(panel.choices.pending.is_empty() and view.reader.worker_file==null and panel.report.tool.projection==24,"cancel preserves previous result")
		var invalid:=OS.get_user_data_dir().path_join("bad-%s.qsweep"%Time.get_ticks_usec())
		var output:=FileAccess.open(invalid,FileAccess.WRITE)
		output.store_string("{}")
		output.close()
		view.import_part(invalid)
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		DirAccess.remove_absolute(invalid)
		check(panel.visible and view.message.text.contains("Still showing clamp.qsweep"),"failed motion import preserves replay")
	view.sample()
	check(not panel.layer.visible and not panel.playing and view.scene.lines.visible,"sample clears motion")
	check(panel.choices.results.is_empty() and panel.choices.source_path.is_empty(),"no library ranking carried across jobs")

func check_choices(app,view):
	var panel=view.motion
	var choices=panel.choices
	var key:=InputEventKey.new()
	key.pressed=true
	key.keycode=KEY_L
	app._unhandled_key_input(key)
	check(choices.visible and choices.rows.item_count==3 and not panel.options.visible,"find tools sample via keyboard")
	check(choices.source=="Built-in tools" and choices.selected==0 and choices.rows.get_item_metadata(0)==27,"first tool is T27")
	check(choices.verdict.text.contains("T27") and choices.omissions.text=="2 skipped","proposal and skipped counts")
	check(not view.scene.contact and panel.report.tool.projection==24 and panel.report.moves.size()==4,"candidate replay")
	check(choices.skip_text.text.contains("T37") and choices.skip_text.text.contains("T40"),"wrong width and unresolved tip omitted")
	choices.select(1)
	check(view.scene.contact and panel.summary.text.contains("Shank") and panel.index==0,"short flute contacts stock")
	var shank:Vector3=panel.tool.position
	choices.swap()
	check(shank==panel.tool.position and choices.render_pair().contains("No surface point reported"),"shank conflict matched without inventing witness")
	choices.swap()
	check(choices.selected==1 and view.scene.contact,"return to the same shank conflict")
	choices.select(2)
	check(view.scene.contact and panel.summary.text.contains("Holder") and panel.index==2,"short projection contacts clamp")
	for dimensions in [Vector2i(1024,680),Vector2i(1440,900),Vector2i(2560,1440)]:
		root.size=dimensions
		await process_frame
		await process_frame
		for control in [choices.rows,choices.omissions,choices.compare,choices.save,panel.rows,panel.play,panel.pose,panel.removal,view.message]:
			check(app.get_rect().encloses(control.get_global_rect()),"library motion controls fit %s"%dimensions)
	var demo:Dictionary=view.part.demo.library
	var tools:=Tools.parse_library(demo)
	for i in choices.results.size():
		var parsed:Dictionary=tools[int(view.part.demo.choices.order[i])]
		var tool:Dictionary=choices.results[i].tool
		check(parsed.tool_number==choices.rows.get_item_metadata(i) and parsed.flute==tool.flute and parsed.plan==tool.projection and parsed.d==tool.diameter,"cached replay uses exact Fusion geometry")
	var duplicate:Dictionary=demo.data[0].duplicate(true)
	duplicate.type="drill"
	var parsed:=Tools.parse_library({"data":[demo.data[0],duplicate]})
	check(choices.reason(parsed[0],panel.report.tool).contains("Duplicate"),"duplicate conflicts with skipped row")
	tools[0].measured_text="17"
	check(choices.reason(tools[0],panel.report.tool).contains("measured"),"changed inspector measurement held")
	tools[0].tool_number=null
	check(choices.reason(tools[0],panel.report.tool).contains("number"),"number required")
	choices.load_doc({"data":[demo.data[3],demo.data[4]]},"unusable.json")
	check(choices.verdict.text.contains("No eligible") and choices.results.is_empty() and not choices.rows.visible and panel.summary.text.contains("Holder"),"no eligible rows clears previous candidate")
	choices.load_doc({},"bad.json")
	check(view.message.text.contains("unchanged") and choices.source=="unusable.json","invalid JSON preserves the displayed source")
	choices.use_sample()
	var batch={"source":"adversarial order","labels":["T23","T27"],"skipped":0,"notes":"",
		"tools":[{"number":23,"diameter":6,"projection":18,"flute":10,"overall":45},{"number":27,"diameter":6,"projection":24,"flute":10,"overall":45}]}
	choices.pending=batch
	choices.complete({"order":[0,1],"reports":[choices.results[2],choices.results[0]]})
	check(choices.verdict.text.contains("picked T23") and choices.verdict.text.contains("Candidate T27") and choices.selected==1 and not view.scene.contact,"collision overrides model pick")
	var air:Dictionary=choices.results[1].duplicate(true)
	air.moves.back().total_removed=0
	choices.pending=batch
	choices.complete({"order":[0,1],"reports":[choices.results[0],air]})
	check(choices.verdict.text.contains("No candidate") and choices.render_pair().is_empty(),"an empty cut cannot win")
	choices.use_sample()
	choices.load_doc({},"broken.json")
	choices.select(2)
	check(choices.render_pair().is_empty() and not choices.compare.is_visible_in_tree(),"rejected input cannot reactivate previous comparison")
	check(not choices.valid_reports({"order":[0,0],"reports":[choices.results[2],choices.results[0]]},batch),"duplicate model index rejected")
	if "--step" in OS.get_cmdline_user_args():
		view.drop_files(PackedStringArray([ProjectSettings.globalize_path("res://../examples/pocket-review.json")]))
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(choices.source=="pocket-review.json" and choices.results.size()==1 and choices.verdict.text.contains("No candidate"),"no candidate on collision "+view.message.text)
		check(view.scene.contact and panel.report.tool.projection==18,"live assembly on bundled solid")
		var inch:Dictionary=demo.data[1].duplicate(true)
		inch.unit="inches"
		for field in inch.geometry:
			inch.geometry[field]=inch.geometry[field]/25.4
		choices.load_doc({"data":[inch]},"inch.json")
		while view.reader.pid>0:
			await create_timer(0.05).timeout
		check(choices.source=="inch.json" and not view.scene.contact and is_equal_approx(panel.report.tool.projection,24),"inch library conversion "+view.message.text)
	key.keycode=KEY_ESCAPE
	app._unhandled_key_input(key)
	check(not choices.visible and panel.options.visible and panel.report.tool.projection==18,"back to original assembly")

func check_islands(app,view):
	view.islands()
	var key:=InputEventKey.new()
	key.pressed=true
	for dimensions in [Vector2i(1024,680),Vector2i(1440,900),Vector2i(2560,1440)]:
		root.size=dimensions
		await process_frame
		await process_frame
		check(app.get_rect().encloses(view.controls.back().get_global_rect()),"island toolbar fits %s"%dimensions)
		check(app.get_rect().encloses(view.compare.get_global_rect()),"island review fits %s"%dimensions)
		var pixel:Vector2=view.scene.camera.unproject_position(view.scene.local_point([6,6,50]))
		var pin:int=view.scene.face_at(pixel)
		check(view.lookup.get(pin,-1)==0,"pin belongs to pocket in top view")
		if pin>=0:
			view.pick(pin)
			check(view.note.text.contains("Pin Ø4 mm") and view.note.text.contains("6 mm above"),"pin measurement")
	check(view.measurements.text.contains("Ø75") and view.measurements.text.contains("Islands    8"),"island count and outline")
	check(view.scene.caption.contains("8 mm") and not view.scene.floor_gap.is_empty(),"gap on display")
	key.keycode=KEY_C
	app._unhandled_key_input(key)
	var panel=view.cutters
	panel.sample()
	check(panel.spec.basis.contains("Floor gap") and is_equal_approx(panel.spec.limit,8),"gap sets diameter screen")
	check(panel.result.matches==0 and panel.result.review==3 and panel.result.excluded==3,"islands cannot pass by gap alone")
	var pocket:Dictionary=view.part.features[0].duplicate(true)
	pocket.gap=null
	check(Screen.requirements(view.part,pocket).limit==0,"unknown circular pocket gap cannot pass")
	panel.move_feature(1)
	check(view.scene.floor_gap.is_empty() and panel.spec.basis=="Hole diameter","changing feature clears gap")
	key.keycode=KEY_ESCAPE
	app._unhandled_key_input(key)
	view.sample()
	panel.import_json(ProjectSettings.globalize_path("res://../examples/pocket-review.json"))
	panel.leave()

func check_cutters(app,view):
	var panel=view.cutters
	var sample_path:=ProjectSettings.globalize_path("res://../examples/pocket-review.json")
	var before=app.tools.duplicate(true)
	var key:=InputEventKey.new()
	key.pressed=true
	key.keycode=KEY_C
	app._unhandled_key_input(key)
	check(panel.visible and not view.inspector.visible and panel.mode=="workshop","C opens active workshop comparison")
	check(panel.tools[0].stick==0 and panel.tools[0].holder==0 and not panel.tools[0].confirmed,"ignore unrelated fixture measurements")
	panel.sample()
	check(panel.spec.limit==12 and panel.spec.basis=="Corner R6" and panel.spec.depth==9,"corner limits pocket")
	check(panel.result.matches==3 and panel.result.review==2 and panel.result.excluded==1,"sample pocket groups")
	check(panel.skipped==1 and panel.reasons.contains("unsupported"),"demo skip reason")
	check(panel.result.rows[0].index==0 and panel.result.rows[2].index==3,"stable source order within groups")
	check(panel.columns[0][1].text=="< 12" and panel.columns[1][1].text=="≥ 9","threshold table")
	for dimensions in [Vector2i(1024,680),Vector2i(1440,900),Vector2i(2560,1440)]:
		root.size=dimensions
		panel.select(4)
		await process_frame
		await process_frame
		check(panel.confirm.visible and app.get_rect().encloses(panel.confirm.get_global_rect()),"tip review in bounds at %s"%dimensions)
		check(app.get_rect().encloses(panel.get_global_rect()) and app.get_rect().encloses(view.message.get_global_rect()),"tool panel and note in bounds at %s"%dimensions)
		check(panel.rows.size.y>=110,"usable tool list at %s"%dimensions)
	panel.select(0)
	panel.move_feature(1)
	check(view.selected==1 and panel.spec.limit==8 and panel.result.matches==2,"width replaces pocket radius on slot switch")
	check(view.scene.cutter_diameter==6 and panel.verdict.text=="Size match","selected diameter shown")
	panel.rows.grab_focus()
	await process_frame
	var down:=InputEventKey.new()
	down.keycode=KEY_DOWN
	down.pressed=true
	root.push_input(down)
	await process_frame
	check(panel.current==1 and panel.identify.text.contains("T12"),"arrow selects next tool and refreshes details %d %s %s"%[panel.current,panel.identify.text,panel.rows.has_focus()])
	panel.select(panel.result.rows.size()-1)
	check(view.scene.cutter_diameter==12 and panel.verdict.text=="Excluded","oversize row redrawn")
	view.pick(int(view.part.features[5].faces[0]))
	check(panel.spec.hold.contains("+Z") and panel.result.matches==0 and view.scene.cutter_diameter==0,"side drilling held")
	view.show_list(true)
	check(not panel.visible and not view.compare.visible and view.scene.cutter_diameter==0,"face has no stale comparison")
	view.show_list(false)
	view.drop_files(PackedStringArray([sample_path]))
	check(panel.visible and panel.source=="pocket-review.json" and panel.skipped==1 and panel.tools.size()==3,"JSON drop switches source")
	check(panel.result.matches==1 and panel.identify.text.contains("T23"),"stable original tool identity")
	panel.select(1)
	panel.verify()
	check(panel.result.matches==2 and panel.identify.text.contains("T21") and panel.confirm.visible,"confirmation preserves selection")
	panel.verify()
	check(panel.result.matches==1 and not panel.tools[0].confirmed,"revocation recomputes")
	panel.import_json(ProjectSettings.globalize_path("res://missing-library.json"))
	check(panel.source=="pocket-review.json" and view.message.text.contains("unchanged"),"failed load preserves previous library")
	panel.load_doc({"data":[{"type":"drill"}]},"empty","file")
	check(panel.tools.size()==3 and view.message.text.contains("unsupported"),"all skipped reports failure")
	view.bridge()
	check(not panel.visible and view.scene.cutter_diameter==0,"part switch clears tool overlay")
	panel.open()
	check(panel.spec.blocked and panel.result.matches==0 and view.message.text.contains("obstructed"),"bridge obstruction prevents matches")
	check(not view.scene.obstruction.is_empty(),"obstruction stays on comparison")
	key.keycode=KEY_ESCAPE
	app._unhandled_key_input(key)
	check(view.visible and not panel.visible and view.scene.cutter_diameter==0,"escape returns to features")
	view.sample()
	check(before==app.tools,"comparison cannot modify workshop")
	check_dimensional_cases(view)

func check_dimensional_cases(view):
	var pocket:Dictionary=view.part.features[0].duplicate(true)
	pocket.corner_radius=3.15
	var spec:=Screen.requirements(view.part,pocket)
	var item:Dictionary=Shop.read_json("res://geometry/sample-library.json").data[3]
	var tool:Dictionary=Tools.parse_library({"data":[item]})[0]
	check(is_equal_approx(tool.d,6.35) and Screen.evaluate(tool,spec).state==Screen.EXCLUDE,"quarter inch cutter too large for R3.15 corner")
	pocket.erase("profile")
	check(Screen.requirements(view.part,pocket).limit==0,"unknown pocket cannot pass by bounding box")
	var hole:Dictionary=view.part.features[3].duplicate(true)
	hole.diameter=12.0
	hole.depth=15.0
	tool.merge({"d":8.0,"flute":12.0,"plan":15.0},true)
	spec=Screen.requirements(view.part,hole)
	check(Screen.evaluate(tool,spec).state==Screen.EXCLUDE,"short flute excluded even without a probe hit")
	tool.flute=15.0
	check(Screen.evaluate(tool,spec).state==Screen.REVIEW,"projection equal to required reach held")
	tool.plan=19.0
	check(Screen.evaluate(tool,spec).state==Screen.MATCH,"full flute and positive nominal projection")
	for value in ["15","16","invalid","0","50","1e500","14"]:
		tool.measured_text=value
		check(Screen.evaluate(tool,spec).state==Screen.REVIEW,"measured reach held "+value)
	tool.measured_text="19"
	check(Screen.evaluate(tool,spec).state==Screen.MATCH,"consistent projection still only a size match")
	tool.erase("measured_text")
	tool.d=12.0
	check(Screen.evaluate(tool,spec).state==Screen.REVIEW,"equal diameter held")
	tool.d=8.0
	hole.access[0].status="unknown"
	check(Screen.evaluate(tool,Screen.requirements(view.part,hole)).state==Screen.REVIEW,"incomplete probe held")
	hole.access.clear()
	check(Screen.evaluate(tool,Screen.requirements(view.part,hole)).state==Screen.REVIEW,"absent probe held")
	hole.axis=[0.001,0,0.9999995]
	check(Screen.requirements(view.part,hole).limit==0,"near vertical is not vertical")
	var repeated=Tools.parse_library({"data":[item,{"type":"drill","post-process":{"number":12}}]})
	var slot_spec:=Screen.requirements(view.part,view.part.features[1])
	check(Screen.evaluate(repeated[0],slot_spec).state==Screen.REVIEW,"duplicate number on skipped row held")
	item.description="6 mm flat"
	for field in ["RE","TA"]:
		var invalid:=item.duplicate(true)
		invalid.geometry[field]=0.5
		check(Tools.parse_library({"data":[invalid]}).is_empty(),"name cannot override "+field)
	var bad:=tool.duplicate(true)
	bad.plan=NAN
	check(Screen.evaluate(bad,spec).state==Screen.REVIEW,"nonfinite dimension held")

func check_log(app,base:String):
	var book=app.logbook
	book.open_log()
	await process_frame
	check(book.visible and not app.workbench.visible,"review workspace replaces active controls")
	check(book.doc.best==1 and book.selected==0,"selection and proposed alternative kept separate")
	check(book.choice.is_item_disabled(3),"held tool cannot be shortlisted")
	check(book.grid.get_root().get_child_count()==3,"all assemblies compared")
	check(book.note.get_theme_color("font_color").srgb_to_linear().get_luminance()<0.1,"typed notes are readable")
	check(book.actual.get_theme_color("font_color").srgb_to_linear().get_luminance()<0.1,"measurement input contrast")
	check(book.grid.get_root().get_child(0).get_text(4)=="24.0" and book.grid.get_root().get_child(1).get_text(4)=="32.0","measured projection directly visible")
	check(book.grid.get_root().get_child(0).get_text(5)=="-4.000" and book.chart.required==2,"show measured gap and threshold")
	check(book.chart.visible and book.chart.row.gap_plan==4 and book.chart.row.gap_actual==-4,"signed chart values")
	for size in [Vector2i(1024,680),Vector2i(1280,800),Vector2i(2560,1440)]:
		root.size=size
		await process_frame
		await process_frame
		check(app.get_rect().encloses(book.submit.get_global_rect()),"review action in window %s"%size)
		check(book.grid.size.x>480 and book.grid.size.y>=142,"comparison readable at %s"%size)
		check(book.grid.get_global_rect().end.x<=book.right.global_position.x,"table separate from inputs %s"%size)
	book.save_review()
	check(book.path.is_empty() and not book.message.text.is_empty(),"decision and note required")
	book.choice.select(1)
	book.note.text="Holder hits jaw"
	book.grid.get_root().get_child(1).select(0)
	await process_frame
	check(book.selected==1 and not book.choice.is_item_disabled(3),"select T7 for review")
	check(book.choice.selected==-1 and book.note.text.is_empty(),"no stale T4 decision on T7")
	book.grid.get_root().get_child(0).select(0)
	check(book.note.text=="Holder hits jaw" and book.choice.selected==1,"unsaved notes stay with their tool in this table")
	book.grid.get_root().get_child(1).select(0)
	book.show_selected()
	check(app.cell.mode==2 and app.selected==1 and app.workbench.visible,"inspect reviewed tool in section")
	book.open_log()
	book.choice.select(3)
	book.note.text="Review the wider gap in CAM"
	book.save_review()
	await process_frame
	var file:String=book.path
	check(not file.is_empty() and book.history.visible,"saved review opens as historical")
	if file.is_empty():
		book.close_log()
		return
	check(book.doc.practice and book.doc.selected==1 and book.doc.best==1,"preserved review")
	check(not book.inspect.visible and not book.draft.visible,"no direct loading of saved setup into live job")
	check(not FileAccess.get_file_as_string(file).contains("Haas"),"no tool description in review")
	var id:String=book.link
	var hash_before:=FileAccess.get_sha256(file)
	check(Review.append_result(file,"different",18000,50,1,1,0).is_empty(),"block wrong job")
	check(Review.append_result(file,id,18000,50,3,1,0).is_empty(),"reject unknown row")
	check(Review.append_result(file,id,18000,50,1,2,-1).is_empty(),"missing rework minutes")
	check(Review.append_result(file,id,18000,0,1,1,0).is_empty(),"blank tolerance never produces a result")
	book.actual.text="18.070"
	book.limit.text="0.050"
	book.preview()
	check(book.band.visible and book.delta.text.contains("0.020 mm outside"),"reports excess separately from deviation")
	book.used.select(1)
	book.outcome.select(2)
	book.save_observation()
	check(book.readings.is_empty(),"block incomplete rework observation")
	book.minutes.text="12"
	book.save_observation()
	await process_frame
	check(book.readings.size()==1 and book.detail.text.contains("Other tool"),"record disagreement")
	var invalid_observation:Dictionary=book.readings[0].duplicate(true)
	invalid_observation.actual=null
	check(not Review.valid_result(book.doc,invalid_observation,id),"malformed observations skipped")
	invalid_observation.actual=18000
	invalid_observation.used=99
	check(not Review.valid_result(book.doc,invalid_observation,id),"invalid tool reference rejected")
	check(book.recorded_band.visible and book.recorded_band.reading.excess==20,"result chart remains visible after save")
	check(book.detail.text.contains("12 min rework") and book.detail.text.contains("0.020 mm"),"result retains rework and error")
	check(book.actual.text.is_empty() and book.limit.text.is_empty() and book.add.disabled,"new result starts blank")
	book.actual.text="17.95"
	book.limit.text=".05"
	book.preview()
	check(book.delta.text.contains("Within band"),"inclusive lower tolerance")
	book.save_observation()
	check(book.readings.size()==2 and hash_before==FileAccess.get_sha256(file),"results never replace original review")
	book.close_log()
	app.reset_example(1)
	book.open_log()
	check(book.doc.best==-1 and book.doc.rows.size()==2,"new job starts independently")
	book.open_saved(1)
	check(book.doc.rows.size()==3 and book.readings.size()==2,"saved history loads on other shop")
	book.display_observation(0)
	check(book.recorded_band.reading.delta==-50 and book.recorded_band.reading.excess==0,"restore latest signed result")
	book.display_observation(1)
	check(book.recorded_band.reading.delta==70 and book.recorded_band.reading.excess==20,"compare original observation")
	book.close_log()
	check(app.tools.size()==2 and app.selected==0 and app.evaluated.best==-1,"history does not alter live shop")
	app.switch_part(true)
	app.focus_pocket(2)
	book.open_log()
	check(not book.chart.visible and book.grid.get_column_title(5)=="Ø diff.","no jaw chart for enclosure")
	check(book.doc.feature.begins_with("P3") and Review.nominal(book.doc)==10300,"preserve pocket and nominal diameter")
	check(book.doc.best==-1 and book.doc.rows[0].holder==null,"no fictitious enclosure clearance")
	check(Review.compare(book.doc,10350,50).excess==0,"inclusive upper tolerance")
	check(Review.compare(book.doc,10351,50).excess==1,"one micrometre over")
	for v in ["","0","1e2","0.0001","-1","100.001","1,2","1.","1.1.1"]:
		check(Review.microns(v)==-1,"unsupported number "+v)
	var broken:Dictionary=book.doc.duplicate(true)
	broken.saved="2026-12-22 12:00:00"
	broken.note="practice"
	broken.decision=0
	broken.target=null
	check(not Review.valid_review(broken),"enclosure requires known diameter")
	broken.target=10.3
	broken.rows[0].gap_actual=1
	check(not Review.valid_review(broken),"malformed comparison rejected")
	broken.rows[0].gap_actual=null
	check(Review.valid_review(broken),"valid sample review")
	broken.selected=5000
	check(Review.save(broken,base).is_empty(),"invalid review refused")
	var obs:=file+".results"
	for name in DirAccess.get_files_at(obs):
		DirAccess.remove_absolute(obs.path_join(name))
	DirAccess.remove_absolute(obs)
	var bad:=FileAccess.open(file,FileAccess.WRITE)
	bad.store_string('{"schema":"unknown"}')
	bad.close()
	book.open_saved(1)
	check(book.path.is_empty() and book.message.text.contains("cannot be read"),"broken review fails closed")
	check(Review.append_result(file,id,10300,50,1,1,0).is_empty(),"stale result fails closed")
	DirAccess.remove_absolute(file)
	book.close_log()

func check_agent(v):
	v.enter()
	v.sample()
	v.cutters.sample()
	var a=v.canvas.agent
	v.canvas.options.get_popup().id_pressed.emit(5)
	await process_frame
	check(v.planner.visible and a.dialog.visible and a.folder.is_empty(),"agent panel grants nothing on open")
	check(not a.permission.button_pressed,"fixture lock is the default")
	check(a.dialog.size.x<=620 and a.dialog.size.y<=560,"agent dialog fits on first open "+str(a.dialog.size))
	a.dialog.hide()
	var problem:String=a.begin(true)
	check(problem.is_empty(),"open private bridge "+problem)
	if problem:
		return
	var path:String=a.folder
	check(FileAccess.file_exists(path.path_join("active")) and a.stop_button.is_visible_in_tree(),"connection indicator and live marker")
	var ctl=a.controls
	var rejected:Dictionary=ctl.execute("qcam_preview",{"revision":1,"extra_box":[1,2,0,3,4,5]})
	check(rejected.has("error") and v.planner.fixture.text.is_empty(),"invalid proposal is atomic")
	var valid:Dictionary=ctl.execute("qcam_preview",{"revision":1,"extra_box":[-46,-1,16,-43,1,32],"stepdown":3.0})
	check(valid.get("revision")==2 and v.planner.preview.bounds.size()==6,"explicitly allowed fixture is drawn")
	check(ctl.execute("qcam_preview",{"revision":1,"stepdown":1.0}).has("error"),"old revision cannot change the draft")
	a.open()
	check(a.permission.disabled and a.start_over.visible,"live permissions fixed")
	a.restore()
	check(v.planner.fixture.text.is_empty() and v.planner.request().settings.stepdown==2.5,"operator restores the starting setup")
	v.planner.edits.stepdown.text="4"
	a.next_poll=0
	a._process(0.1)
	check(a.folder.is_empty() and not DirAccess.dir_exists_absolute(path),"manual edit revokes access and clears session")
	check(a.begin(false).is_empty(),"connect again")
	a.deadline=0
	a._process(0.1)
	check(a.folder.is_empty() and not a.stop_button.is_visible_in_tree(),"session expiration")
	v.planner.leave()
	v.sample()
