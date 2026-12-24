extends VBoxContainer
## One selection shared by the projected drawing, coverage and 3D inspector.
const Screen=preload("res://geometry/cutter_screen.gd")
var sheet:=preload("res://geometry/part_sheet.gd").new()
var rows:=preload("res://geometry/check_table.gd").new()
var view
var app
var heading:Label
var origin:Label
var summary:Label
var subhead:Label
var detail:Label
var spacing:Label
var pick_tools:Button
var example:Button
var datum:Button
var units:Button
var setup:Button
var compare:Button
var save:Button
var actions:HBoxContainer
var picker:=FileDialog.new()
var reports:=[]
var changes:=PackedStringArray()
var saved:=""
var limited:=false

func build(owner,workspace):
	view=owner
	app=view.app
	hide()
	add_theme_constant_override("separation",10)
	workspace.add_child(sheet)
	sheet.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
	sheet.hide()
	sheet.picked.connect(pick)
	var top:HBoxContainer=app.row(self,4)
	heading=app.text(top,"",21)
	app.gap(top)
	app.action(top,"Back to 3D",leave)
	origin=app.text(self,"",15,app.DIM)
	origin.clip_text=true
	summary=app.text(self,"",16,app.INK,true)
	actions=app.row(self,5)
	datum=app.action(actions,"Measure from here",mark)
	units=app.action(actions,"Show inches",toggle_units)
	pick_tools=app.action(actions,"Fusion JSON…",view.cutters.choose)
	example=app.action(actions,"",alternate)
	example.tooltip_text="Switch between two bundled tool libraries. Replaces session measurements."
	add_child(rows)
	rows.build(app,0)
	rows.custom_minimum_size.y=115
	rows.picked.connect(pick)
	var box:VBoxContainer=app.column(app.frame(self,app.DEEP,13,13),7)
	subhead=app.text(box,"",18,app.INK,true)
	detail=app.text(box,"",15,app.DIM,true)
	spacing=app.text(box,"",15,app.GREEN,true)
	var proceed:HBoxContainer=app.row(self,5)
	compare=app.action(proceed,"Compare tools",compare_selected,true)
	compare.size_flags_horizontal=SIZE_EXPAND_FILL
	setup=app.action(proceed,"Plan slot",plan_selected)
	save=app.action(self,"Save part review…",choose_save)
	app.text(self,"Dimensions only. No machining approval.",14,app.DIM)
	add_child(picker)
	picker.use_native_dialog=true
	picker.access=FileDialog.ACCESS_FILESYSTEM
	picker.file_mode=FileDialog.FILE_MODE_SAVE_FILE
	picker.filters=PackedStringArray(["*.html ; Local part review"])
	picker.file_selected.connect(write)
	picker.canceled.connect(func(): saved="")

func enter(drawing:bool):
	if view.reader.pid>0 or view.part.is_empty():
		return
	view.suite.inspect()
	if view.surfaces and not view.part.features.is_empty():
		view.show_list(false,view.lookup.get(view.selected,0))
	view.inspector.hide()
	show()
	sheet.project(view)
	sheet.visible=drawing
	view.canvas.dock.visible=not drawing
	heading.text="Drawing" if drawing else "Tool coverage"
	datum.visible=drawing
	units.visible=drawing
	pick_tools.visible=not drawing
	example.visible=not drawing
	refresh()
	rows.grab_focus()
	view.canvas.sync()

func leave():
	if not visible:
		return
	hide()
	saved=""
	sheet.hide()
	view.canvas.dock.show()
	view.inspector.show()
	view.canvas.sync()
	view.status("Select a feature in the model or open Project.",app.DIM)

func alternate():
	if view.cutters.mode in ["sample","auto"]:
		var doc:Dictionary=JSON.parse_string(FileAccess.get_file_as_string(view.CLAMP))
		view.cutters.load_doc(doc.demo.library,"Motion sample","alternate")
	else:
		view.cutters.sample()

func mark():
	sheet.datum=-1 if sheet.datum>=0 else view.selected
	update_selection()

func toggle_units():
	sheet.inch=not sheet.inch
	refresh()

func pick(index:int):
	if index>=0 and index<view.part.features.size() and view.reader.pid<=0:
		if view.surfaces:
			view.show_list(false,index)
		else:
			view.select(index)

func compare_selected():
	leave()
	view.cutters.open()

func plan_selected():
	leave()
	view.planner.open()

func describe(f:Dictionary) -> String:
	if not sheet.visible or not sheet.inch:
		return view.short_size(f)
	if f.has("diameter"):
		return "Ø"+view.mm(f.diameter/25.4)
	if f.get("profile")=="circular":
		return "Ø"+view.mm(f.width/25.4)
	var dims:Array=[f.length,f.width] if f.has("length") else f.span
	var values:=[]
	for value in dims:
		values.append(value/25.4)
	return view.dims(values)

func feature_title(i:int) -> String:
	return "%s %d"%[view.part.features[i].kind,view.number[i]]

func refresh():
	if not visible:
		return
	saved=""
	var c=view.cutters
	var features:Array=view.part.features
	var drawing:=sheet.visible
	rows.set_column_expand_ratio(0,6)
	rows.set_column_expand_ratio(1,4)
	rows.set_column_expand_ratio(2,5)
	var source:String=c.source
	example.text="Motion sample" if c.mode in ["sample","auto"] else "Sample library"
	limited=features.size()*c.tools.size()>100000 or c.rejected or c.tools.is_empty()
	reports=[]
	rows.reset()
	var total:=0
	for i in features.size():
		var f:Dictionary=features[i]
		var names:=PackedStringArray()
		var spec:=Screen.requirements(view.part,f)
		var why:String=spec.hold
		var candidates:=0
		if not limited:
			for tool in c.tools:
				var result:=Screen.evaluate(tool,spec)
				if result.state==Screen.MATCH:
					names.append(tool.identity)
				elif result.state==Screen.REVIEW:
					candidates+=1
		if names.is_empty() and why.is_empty():
			why="%d tools need review. Compare tools for reasons."%candidates if candidates else "No tool meets the listed dimensions."
		if not names.is_empty():
			total+=1
			why="Dimension matches only. Check access and setup."
		var state:="Unchecked" if limited else ("Review" if names.is_empty() else "%d match%s"%[names.size(),"" if names.size()==1 else "es"])
		reports.append({"names":names,"state":state,"why":why})
		var title:=feature_title(i)
		var tint:Color=app.DIM if drawing else (app.GREEN if names.size()>0 else app.GOLD)
		var depth:=sheet.format_mm(f.depth)
		var measure:=("Span " if f.kind=="Bore segment" else "")+depth
		rows.append([title,describe(f),measure if drawing else state],tint,title+"   ·   "+describe(f)+"   ·   "+measure+"   ·   "+state)
	origin.text="STEP   ·   Source unit   "+view.part.units if drawing else source+"   ·   %d tools   ·   %d skipped"%[c.tools.size(),c.skipped]
	origin.tooltip_text=origin.text
	units.text="Show mm" if sheet.inch else "Show inches"
	summary.text="%d of %d features have a size match"%[total,features.size()]
	if limited:
		summary.text="Select a valid library." if c.rejected or c.tools.is_empty() else "Use a smaller library. Limit 100,000 feature and tool pairs."
	if drawing:
		var size_text:=PackedStringArray()
		for n in view.part.size:
			size_text.append(view.mm(n/25.4 if sheet.inch else n))
		summary.text=" × ".join(size_text)+(" in" if sheet.inch else " mm")+"    ·    "+str(features.size())+" features"
		view.status("Top and front projections include hidden edges. Select an opening or a row to measure XY spacing. Reference only.",app.DIM)
	else:
		view.status("All recognized features   ·   +Z full-wall sizing in mm. Review unclassified faces separately. Toolpaths unchecked.",app.DIM)
	if c.rejected:
		view.status("Library rejected. Choose Fusion JSON again. Coverage and export are unavailable.",app.ALERT)
	save.disabled=limited or features.is_empty()
	update_selection()

func update_selection():
	if not visible:
		return
	var i:int=view.selected
	saved=""
	var active:bool=not view.surfaces and i>=0 and i<reports.size()
	compare.visible=active
	setup.visible=active and view.planner.available()
	datum.disabled=not active
	sheet.queue_redraw()
	spacing.hide()
	if not active:
		subhead.text="Select a recognized feature"
		detail.text="Use Back to 3D and the inspector for individual faces."
		return
	rows.focus_row(i)
	var f:Dictionary=view.part.features[i]
	subhead.text=feature_title(i)+"    ·    "+describe(f)+(" in" if sheet.visible and sheet.inch else " mm")
	if sheet.visible:
		datum.text="Clear origin" if sheet.datum>=0 else "Measure from here"
		detail.text="Center XYZ    "+sheet.format_mm(f.center[0])+"    "+sheet.format_mm(f.center[1])+"    "+sheet.format_mm(f.center[2])
		spacing.text=sheet.spacing(i)
	else:
		var r:Dictionary=reports[i]
		detail.text="Unchecked" if limited else r.why
		spacing.text="    ".join(r.names.slice(0,6))+("   +%d"%(r.names.size()-6) if r.names.size()>6 else "")
	spacing.visible=not spacing.text.is_empty()

func html() -> String:
	if limited or not visible or view.cutters.rejected or view.reader.pid>0 or reports.is_empty():
		return ""
	var table:=PackedStringArray()
	for i in reports.size():
		var f:Dictionary=view.part.features[i]
		var r:Dictionary=reports[i]
		var label:String=", ".join(r.names).xml_escape() if r.names.size()>0 else "Review"
		table.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s<br><small>%s</small></td></tr>"%[feature_title(i).xml_escape(),view.short_size(f),view.mm(f.depth),view.dims(f.center,", "),label,r.why.xml_escape()])
	var title:String=view.title.text.replace("\\","/").get_file().xml_escape()
	var source:String=view.cutters.source.replace("\\","/").get_file().xml_escape()
	var extra:=""
	if sheet.datum>=0 and not view.surfaces and view.selected!=sheet.datum:
		extra="<p>%s to %s · %s</p>"%[feature_title(sheet.datum),feature_title(view.selected),sheet.spacing(view.selected).replace("\n"," · ")]
	if not changes.is_empty():
		var safe:=PackedStringArray()
		for line in changes:
			safe.append(line.xml_escape())
		extra+="<details><summary>Library differences by unique tool number</summary><p>Identity and holder unverified.</p><p>"+"<br>".join(safe)+"</p></details>"
	var run:String=view.suite.last_run
	if not run.is_empty():
		extra+="<p>Last slot simulation · "+run.xml_escape()+"</p>"
	return """<!doctype html><html lang="en"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>QCAM · Part review</title><style>body{max-width:950px;margin:36px auto;padding:0 20px;color:#25272a;font:16px/1.45 system-ui;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}svg{width:100%%;max-height:335px;background:#f6f7f8}table{border-collapse:collapse;width:100%%;font-size:14px}td,th{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #ddd}small{color:#535a63}tr{break-inside:avoid}h1{letter-spacing:-1px}</style>
<small>QCAM · Part review · %s UTC</small><h1>%s</h1>
<p>%s mm · Source unit %s · Top and front with hidden edges</p>%s
<p>Library · %s · %d rows skipped. Table dimensions in mm. The last column lists size matches only.</p>%s
<table><tr><th>Feature</th><th>Size</th><th>Depth or span</th><th>Center XYZ</th><th>+Z sizing</th></tr>%s</table>
<p>Recognized features only. Review other faces, tooling, fixture, actual setup and motion separately in CAM. No machining approval.</p></html>"""%[Time.get_datetime_string_from_system(true,true),title,view.dims(view.part.size),str(view.part.units).xml_escape(),sheet.svg(),source,view.cutters.skipped,extra,"".join(table)]

func choose_save():
	saved=html()
	if saved.is_empty():
		return
	picker.current_file="QCAM-part-review.html"
	picker.popup_centered_ratio(0.7)

func write(path:String):
	var content:=saved
	saved=""
	if content.is_empty() or not visible or not path.is_absolute_path() or path.get_extension().to_lower()!="html" or FileAccess.file_exists(path):
		view.status("Choose a new .html file for the current review.",app.ALERT)
		return
	var file:=FileAccess.open(path,FileAccess.WRITE)
	if file:
		file.store_string(content)
		file.flush()
		var ok:=file.get_error()==OK
		file.close()
		if ok:
			view.status("Saved "+path.get_file()+" locally. Review names and dimensions before sharing.",app.DIM)
			return
	view.status("Could not save this review.",app.ALERT)
