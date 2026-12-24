extends VBoxContainer

const Shop = preload("res://workshop.gd")
const Tools = preload("res://tools.gd")
var app
var pages:=[]
var values:={}
var locals:=[]
var library_rows:=[]
var stored:=OptionButton.new()
var message:Label
var library_status:Label
var start:Button
var resume:Button
var base:=Shop.HOME

func page(title:String,detail:String) -> VBoxContainer:
	var box:VBoxContainer=app.column(self,13)
	pages.append(box)
	app.text(box,title,23,app.INK,true)
	app.text(box,detail,15,app.DIM,true)
	return box

func entry(parent:Control,title:String,key:String,hint:String):
	app.text(parent,title,15)
	var edit:LineEdit=app.editor(parent)
	edit.placeholder_text=hint
	edit.max_length=36 if key in Shop.NAMES else 10
	edit.text_submitted.connect(func(_text): edit.release_focus())
	values[key]=edit

func build(host):
	app=host
	size_flags_horizontal=SIZE_EXPAND_FILL
	add_theme_constant_override("separation",13)
	var first:=page("Your workshop","Use your own three-axis mill and tools to review the camera fixture. All dimensions are in mm.")
	app.action(first,"Set up a mill",begin,true)
	first.add_child(stored)
	stored.fit_to_longest_item=false
	stored.custom_minimum_size.y=38
	app.paint(stored,false)
	stored.add_theme_stylebox_override("normal",app.skin(app.DEEP))
	stored.add_theme_constant_override("modulate_arrow",1)
	start=app.action(first,"Open saved setup",use_saved,true)
	app.text(first,"Explore the same job",19)
	app.text(first,"Two sample shops, one plate. Compare how the available tools change the decision.",15,app.DIM,true)
	for i in range(2):
		var b:Button=app.action(first,["Shop A    Three assemblies","Shop B    Two assemblies"][i],host.reset_example.bind(i))
		b.add_theme_stylebox_override("normal",app.skin(app.RAISED,8,12,12))
	resume=app.action(first,"Back to current review",host.close_setup)
	var mill:=page("1    Machine","Record total axis travel. QCAM only checks the minimum span needed to reach the pocket walls.")
	entry(mill,"Machine name","mill","Mill 01")
	entry(mill,"Spindle interface","interface","Enter the installed interface")
	entry(mill,"X travel","x","mm")
	entry(mill,"Y travel","y","mm")
	entry(mill,"Z travel","z","mm")
	app.action(mill,"Continue to workholding",advance.bind(1),true)
	app.action(mill,"Back",show_page.bind(0))
	var fixture:=page("2    Workholding","This study uses the 100 × 60 × 26 mm demo plate and one straight jaw. Record the shop’s planned setup.")
	entry(fixture,"Vise or fixture name","vise","Fixture ID")
	entry(fixture,"Planned jaw rise","plan_jaw","−20 to 30 mm")
	app.text(fixture,"Measure from the plate top. A jaw above the plate is positive.",14,app.DIM,true)
	entry(fixture,"Required gap","margin","0.001 to 7 mm")
	app.text(fixture,"Use the minimum clearance specified by your shop. The sample plate has a 7 mm wall.",14,app.DIM,true)
	app.action(fixture,"Continue to tooling",advance.bind(2),true)
	app.action(fixture,"Back",show_page.bind(1))
	var library:=page("3    Tool library","Choose a Fusion tool library exported as JSON. Only straight flat end mills are screened. Missing tip or taper data requires confirmation.")
	app.action(library,"Open library…",host.open_file,true)
	library_status=app.text(library,"No library selected",15,app.DIM,true)
	app.text(library,"A new local snapshot stores machine settings, supported dimensions and tool numbers. It excludes file paths and measured values.",15,app.DIM,true)
	app.text(library,"Confirm jaw height, stickout and holder diameter each time you open a setup.",15,app.DIM,true)
	app.action(library,"Save and open workshop",save_workshop,true)
	app.action(library,"Back",show_page.bind(2))
	message=app.text(self,"",15,app.ALERT,true)
	show_page(0)

func show_page(index:int):
	message.text=""
	for i in range(pages.size()):
		pages[i].visible=i==index
	if index==0:
		locals=Shop.saved(base)
		stored.clear()
		for item in locals:
			stored.add_item(item.title)
		stored.visible=not locals.is_empty()
		start.visible=stored.visible
	get_parent().scroll_vertical=0

func begin():
	for edit in values.values():
		edit.clear()
	library_rows=[]
	library_status.text="No library selected"
	show_page(1)
	values.mill.grab_focus()

func collect() -> Dictionary:
	var machine:={}
	for key in values:
		var content:String=values[key].text.strip_edges()
		if key in Shop.NAMES:
			machine[key]=content
		else:
			machine[key]=content.to_float() if content.is_valid_float() else null
	return machine

func advance(index:int):
	var machine:=collect()
	for key in (["mill","interface","x","y","z"] if index==1 else ["vise","plan_jaw","margin"]):
		var v=machine[key]
		if key in Shop.NAMES:
			if v.is_empty() or v!=v.strip_escapes():
				message.text="Enter a name for each item."
				values[key].grab_focus()
				return
		else:
			var limits:Array=Shop.LIMITS[key]
			if not Tools.number(v) or v<limits[0] or v>limits[1]:
				message.text="Use a value between %s and %s mm."%limits
				values[key].grab_focus()
				return
	show_page(index+1)

func load_library(path:String):
	message.text=""
	var raw=Shop.read_json(path)
	var skips:={}
	var supported:=Tools.parse_library(raw,skips).size()
	library_rows=Shop.inventory(raw)
	if library_rows.is_empty():
		library_status.text="No library selected"
		message.text=Tools.skip_summary(skips) if not skips.is_empty() else "Choose a Fusion tool library (.json) with supported tools, up to 16 MiB and 5,000 rows."
		return
	library_status.text="%d supported   ·   %d omitted"%[supported,library_rows.size()-supported]
	if not skips.is_empty():
		library_status.text+="\n"+Tools.skip_summary(skips)

func save_workshop():
	if library_rows.is_empty():
		message.text="Select a supported library first."
		return
	var path:=Shop.save(collect(),library_rows,base)
	if path.is_empty():
		message.text="Could not save the workshop. Check the entries and available disk space."
		return
	open_workshop(path)

func use_saved():
	if stored.selected>=0 and stored.selected<locals.size():
		open_workshop(locals[stored.selected].path)

func open_workshop(path:String):
	var profile:=Shop.restore(path)
	if profile.is_empty():
		message.text="Could not read this setup. The current review is unchanged."
		return
	app.apply_workshop(profile)
