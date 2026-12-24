extends VBoxContainer

const Review = preload("res://review.gd")
const Band = preload("res://band.gd")
var app
var base:=Review.HOME
var doc:={}
var path:=""
var link:=""
var entries:=[]
var selected:=0
var current:Button
var saved:OptionButton
var title:Label
var job_info:Label
var summary:Label
var best:Label
var grid:=Tree.new()
var chart:=preload("res://gap_chart.gd").new()
var status:Label
var reason:Label
var dimensions:Label
var inspect:Button
var draft:VBoxContainer
var choice:OptionButton
var note:LineEdit
var submit:Button
var history:VBoxContainer
var decision:Label
var results:OptionButton
var detail:Label
var actual:LineEdit
var limit:LineEdit
var used:OptionButton
var outcome:OptionButton
var minutes:LineEdit
var band:=Band.new()
var recorded_band:=Band.new()
var delta:Label
var add:Button
var message:Label
var right:=ScrollContainer.new()
var loading:=false
var readings:=[]
var row_notes:={}

func select_box(parent:Control,items:Array) -> OptionButton:
	var box:=OptionButton.new()
	parent.add_child(box)
	box.fit_to_longest_item=false
	box.custom_minimum_size.y=38
	box.size_flags_horizontal=SIZE_EXPAND_FILL
	app.paint(box,false)
	box.add_theme_stylebox_override("normal",app.skin(app.DEEP,7))
	box.add_theme_color_override("font_color",app.INK)
	box.add_theme_color_override("font_pressed_color",app.INK)
	box.add_theme_color_override("font_hover_pressed_color",app.INK)
	box.add_theme_color_override("font_disabled_color",app.DIM)
	box.add_theme_stylebox_override("disabled",app.skin(app.DEEP,7))
	box.add_theme_constant_override("modulate_arrow",1)
	box.add_theme_constant_override("arrow_margin",10)
	for item in items:
		box.add_item(item)
	return box

func heading(parent:Control,caption:String) -> Label:
	return app.text(parent,caption,14,app.DIM,true)

func build(host):
	app=host
	hide()
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_theme_constant_override("separation",1)
	var top:HBoxContainer=app.row(app.frame(self,app.PANEL,22,12),12)
	app.text(top,"QCAM",21)
	top.add_child(VSeparator.new())
	app.text(top,"Review log",19)
	app.gap(top)
	current=app.action(top,"Current job",open_current,true)
	saved=select_box(top,[])
	saved.custom_minimum_size.x=325
	saved.size_flags_horizontal=SIZE_SHRINK_BEGIN
	saved.item_selected.connect(open_saved)
	app.action(top,"Back to 3D",close_log)
	var body:HBoxContainer=app.row(self,1)
	body.size_flags_vertical=SIZE_EXPAND_FILL
	var left:PanelContainer=app.frame(body,app.DEEP,24,22)
	left.size_flags_horizontal=SIZE_EXPAND_FILL
	var workspace:VBoxContainer=app.column(left,12)
	var hl:HBoxContainer=app.row(workspace)
	title=app.text(hl,"",25)
	app.gap(hl)
	app.text(hl,"Practice    Local only",14,app.GOLD)
	job_info=app.text(workspace,"",15,app.DIM,true)
	best=app.text(workspace,"",17,app.INK,true)
	workspace.add_child(grid)
	configure_grid()
	summary=heading(workspace,"")
	workspace.add_child(chart)
	chart.custom_minimum_size.y=135
	var evidence:VBoxContainer=app.column(app.frame(workspace,app.PANEL,15,12),6)
	var line:HBoxContainer=app.row(evidence)
	status=app.text(line,"",18,app.INK,true)
	status.size_flags_horizontal=SIZE_EXPAND_FILL
	inspect=app.action(line,"Inspect in 3D",show_selected)
	dimensions=heading(evidence,"")
	reason=app.text(evidence,"",15,app.INK,true)
	var panel:PanelContainer=app.frame(body,app.PANEL,22,22)
	panel.custom_minimum_size.x=418
	panel.add_child(right)
	right.horizontal_scroll_mode=ScrollContainer.SCROLL_MODE_DISABLED
	right.follow_focus=true
	var contents:VBoxContainer=app.column(right,12)
	contents.size_flags_horizontal=SIZE_EXPAND_FILL
	draft=app.column(contents,12)
	build_decision()
	history=app.column(contents,10)
	build_measurements()
	message=app.text(contents,"",15,app.ALERT,true)
	app.text(app.frame(self,app.DEEP,21,9),"Practice data only    ·    No shop validation, machine output or model training",14,app.DIM,true)

func configure_grid():
	grid.size_flags_vertical=SIZE_EXPAND_FILL
	grid.custom_minimum_size.y=142
	grid.columns=7
	grid.hide_root=true
	grid.select_mode=Tree.SELECT_ROW
	grid.set_column_titles_visible(true)
	grid.allow_reselect=true
	grid.add_theme_stylebox_override("panel",app.skin(app.PANEL,8,7,5))
	grid.add_theme_stylebox_override("focus",app.focus_ring())
	grid.add_theme_color_override("font_color",app.INK)
	grid.add_theme_color_override("font_selected_color",app.INK)
	grid.add_theme_color_override("title_button_color",app.DIM)
	grid.add_theme_font_size_override("font_size",15)
	grid.add_theme_font_size_override("title_button_font_size",14)
	grid.add_theme_constant_override("v_separation",14)
	grid.add_theme_constant_override("h_separation",6)
	for style in ["selected","selected_focus"]:
		grid.add_theme_stylebox_override(style,app.skin(Color("e1efeb"),5,4,5))
	for style in ["title_button_normal","title_button_hover","title_button_pressed"]:
		grid.add_theme_stylebox_override(style,app.skin(app.PANEL,0,4,10))
	for i in range(7):
		grid.set_column_title(i,["Tool","Cutter Ø","Edge","Planned","Measured","Jaw gap","Finding"][i])
		grid.set_column_title_alignment(i,HORIZONTAL_ALIGNMENT_LEFT)
		grid.set_column_expand_ratio(i,[5,3,3,4,4,4,5][i])
		grid.set_column_clip_content(i,true)
	grid.item_selected.connect(pick)
	grid.item_activated.connect(show_selected)

func build_decision():
	app.text(draft,"Reviewer’s decision",22)
	heading(draft,"Select a tool in the table. Save your assessment alongside QCAM’s finding.")
	choice=select_box(draft,Review.DECISIONS)
	choice.item_selected.connect(func(_index): message.text="")
	heading(draft,"What led to this decision?")
	note=app.editor(draft)
	note.placeholder_text="Example — holder overlaps the jaw"
	note.max_length=180
	submit=app.action(draft,"Save review",save_review,true)
	heading(draft,"Each save creates a separate, unencrypted record on this computer. It includes the shop label, dimensions and your note. Leave out identifying details.")
	heading(draft,"You can add a measurement later. Saved measurements never change the active setup.")

func pair(parent:Control,caption:String,placeholder:String) -> LineEdit:
	var col:VBoxContainer=app.column(parent,5)
	col.size_flags_horizontal=SIZE_EXPAND_FILL
	heading(col,caption)
	var input:LineEdit=app.editor(col)
	input.max_length=10
	input.placeholder_text=placeholder
	return input

func build_measurements():
	app.text(history,"Saved decision",21)
	decision=app.text(history,"",15,app.INK,true)
	results=select_box(history,[])
	results.item_selected.connect(display_observation)
	detail=app.text(history,"",14,app.DIM,true)
	history.add_child(recorded_band)
	recorded_band.custom_minimum_size.y=66
	app.text(history,"Add a practice result",19)
	heading(history,"Which tool was used in this exercise?")
	used=select_box(history,[])
	var sizes:HBoxContainer=app.row(history,10)
	actual=pair(sizes,"Measured (mm)","Value")
	limit=pair(sizes,"Tolerance (±mm)","Required")
	actual.text_changed.connect(preview)
	limit.text_changed.connect(preview)
	history.add_child(band)
	band.custom_minimum_size.y=69
	delta=app.text(history,"",15,app.DIM,true)
	var line:HBoxContainer=app.row(history,10)
	var col:VBoxContainer=app.column(line,5)
	col.size_flags_horizontal=SIZE_EXPAND_FILL
	heading(col,"Part outcome")
	outcome=select_box(col,Review.OUTCOMES)
	minutes=pair(line,"Rework (min)","Optional")
	outcome.item_selected.connect(func(index): minutes.placeholder_text="Required" if index==2 else "Optional")
	add=app.action(history,"Save result",save_observation,true)
	add.add_theme_stylebox_override("disabled",app.skin(app.RAISED,8))
	add.add_theme_color_override("font_disabled_color",app.DIM)
	heading(history,"Use the tolerance from the drawing or an explicit practice assumption. A dimension inside the band cannot establish that the whole part passed.")

func open_log():
	app.running=false
	app.update_play()
	app.workbench.hide()
	show()
	open_current()

func close_log():
	hide()
	app.workbench.show()
	app.log_button.grab_focus()

func open_current():
	path=""
	link=""
	row_notes.clear()
	doc=Review.snapshot(app)
	selected=app.selected
	note.clear()
	choice.select(-1)
	choice.text="Choose a decision"
	message.text=""
	display()

func open_saved(index:int):
	if index<=0 or index>entries.size():
		open_current()
		return
	var target:String=entries[index-1]
	var record:=Review.load_review(target)
	if record.is_empty():
		open_current()
		notify("This file cannot be read. Your active job is unchanged.",false)
		return
	path=target
	link=Review.link_id(path)
	doc=record
	selected=int(doc.selected)
	message.text=""
	display()

func display():
	var live:=path.is_empty()
	app.paint(current,live)
	draft.visible=live
	history.visible=not live
	inspect.visible=live
	entries=Review.history(base)
	saved.clear()
	saved.add_item("Saved reviews   ·   %d"%entries.size())
	saved.set_item_disabled(0,true)
	for entry in entries:
		var stamp:String=entry.get_file().get_basename()
		saved.add_item("%s   %s:%s:%s UTC   ·   %s"%[stamp.left(10),stamp.substr(11,2),stamp.substr(13,2),stamp.substr(15,2),stamp.right(4)])
	saved.select(0 if live else entries.find(path)+1)
	saved.disabled=entries.is_empty()
	title.text=doc.part
	job_info.text="%s    ·    %s    %s\n%s"%[doc.shop,doc.feature,Review.mm(doc.target),doc.context]
	best.text="Largest eligible gap    "+doc.rows[int(doc.best)].name if doc.best>=0 else (
		"Size comparison only    ·    No tool ranked" if doc.part=="OpenPocket" else "No confirmed match")
	loading=true
	grid.clear()
	var shell:bool=doc.part=="OpenPocket"
	grid.set_column_title(4,"Overall" if shell else "Measured")
	grid.set_column_title(5,"Ø diff." if shell else "Jaw gap")
	var root:=grid.create_item()
	var focus_row:TreeItem
	for i in range(doc.rows.size()):
		var row:Dictionary=doc.rows[i]
		var line:=grid.create_item(root)
		line.set_metadata(0,i)
		var measured:="—" if row.stick==null else str(row.stick)
		var gap:="—" if row.gap_actual==null else "%+.3f"%row.gap_actual
		var values:=[row.name.split("/")[0].strip_edges(),str(row.d),str(row.flute),str(row.plan),
			str(row.length) if shell else measured,"%+.3f"%(doc.target-row.d) if shell else gap,Review.STATES[row.state]]
		for j in range(7):
			line.set_text(j,values[j])
			line.set_tooltip_text(j,row.reason if j==6 else values[j])
		line.set_custom_color(6,tint(row.state))
		line.set_custom_color(5,tint(row.state))
		if i==selected:
			focus_row=line
	focus_row.select(0)
	loading=false
	grid.scroll_to_item(focus_row)
	summary.text="%d tools   ·   %d skipped on import   ·   mm   ·   "%[doc.rows.size(),doc.omitted]
	summary.text+="Ø difference = pocket minus cutter" if shell else "Planned and measured lengths below holder"
	if not doc.skips.is_empty():
		summary.text+="\n"+doc.skips.replace("\n","   ·   ")
	if not live:
		decision.text="%s   ·   %s\n%s\n%s"%[doc.rows[int(doc.selected)].name,Review.DECISIONS[int(doc.decision)],doc.note,doc.saved+" UTC"]
		used.clear()
		used.add_item("Unknown or another tool")
		for row in doc.rows:
			used.add_item(row.name)
		used.select(0)
		actual.clear()
		limit.clear()
		outcome.select(0)
		minutes.clear()
		minutes.placeholder_text="Optional"
		show_observations()
		preview()
	display_row()
	right.scroll_vertical=0

func tint(state:String) -> Color:
	if state=="candidate":
		return app.GREEN
	if state in ["exclude","hold"]:
		return app.ALERT
	return app.INK if state=="nominal" else app.GOLD

func pick():
	if loading or not grid.get_selected():
		return
	var index:=int(grid.get_selected().get_metadata(0))
	if selected==index:
		return
	if path.is_empty():
		row_notes[selected]=[choice.selected,note.text]
		var values:Array=row_notes.get(index,[-1,""])
		choice.select(values[0])
		if values[0]==-1:
			choice.text="Choose a decision"
		note.text=values[1]
		message.text=""
	selected=index
	display_row()

func display_row():
	var row:Dictionary=doc.rows[selected]
	chart.compare(row,doc.get("gap_min"))
	status.text=row.name+"     ·     "+Review.STATES[row.state]
	status.add_theme_color_override("font_color",tint(row.state))
	reason.text=row.reason
	dimensions.text="Exposed   %s planned    ·    Overall   %s"%[Review.mm(row.plan),Review.mm(row.length)]
	if doc.part!="OpenPocket":
		dimensions.text+="\nMeasured   %s    ·    Holder Ø   %s"%[Review.mm(row.stick),Review.mm(row.holder)]
		if row.gap_actual!=null:
			dimensions.text+="\nJaw gap   %+.3f mm planned   →   %+.3f mm measured"%[row.gap_plan,row.gap_actual]
	else:
		dimensions.text+="    ·    Diameter difference   %+.3f mm"%(doc.target-row.d)
	choice.set_item_disabled(3,not Review.may_shortlist(row))

func show_selected():
	if not path.is_empty():
		return
	close_log()
	if app.setup.visible:
		app.close_setup()
	app.select_tool(selected)
	app.change_mode(2)

func notify(content:String,success:bool):
	message.text=content
	message.add_theme_color_override("font_color",app.GREEN if success else app.ALERT)
	if not content.is_empty() and not success:
		right.ensure_control_visible.call_deferred(message)

func save_review():
	if not path.is_empty():
		return
	if choice.selected<0 or note.text.strip_edges().is_empty():
		notify("Choose a decision and enter a brief reason.",false)
		return
	doc.selected=selected
	doc.decision=choice.selected
	doc.note=note.text.strip_edges()
	var target:=Review.save(doc,base)
	if target.is_empty():
		notify("Could not save. Check the selected tool, note and disk space.",false)
		return
	entries=Review.history(base)
	open_saved(entries.find(target)+1)
	if path==target:
		notify("Review saved on this device.",true)

func preview(_text:=""):
	var tolerance:=Review.microns(limit.text)
	var c:=Review.compare(doc,Review.microns(actual.text),tolerance)
	band.visible=not c.is_empty()
	add.disabled=c.is_empty()
	band.update_reading(c,tolerance)
	delta.add_theme_color_override("font_color",app.DIM)
	if Review.nominal(doc)<0:
		delta.text="This record has no target to 0.001 mm. Start a new review with a valid target."
	elif c.is_empty():
		delta.text="Enter positive values with up to three decimals. Tolerance must be smaller than the target."
	else:
		delta.text="Deviation  %+.3f mm    ·    "%(c.delta/1000.0)
		delta.text+="Within band" if c.excess==0 else "%.3f mm outside band"%(c.excess/1000.0)
		delta.add_theme_color_override("font_color",app.GREEN if c.excess==0 else app.ALERT)

func save_observation():
	if path.is_empty():
		return
	var v:=minutes.text.strip_edges()
	if (not v.is_empty() and (not v.is_valid_int() or v.to_int()<0 or v.to_int()>10080)) or (outcome.selected==2 and v.is_empty()):
		notify("For rework enter whole minutes from 0 to 10,080.",false)
		return
	var target:=Review.append_result(path,link,Review.microns(actual.text),Review.microns(limit.text),
		used.selected-1,outcome.selected,-1 if v.is_empty() else v.to_int())
	if target.is_empty():
		notify("Could not attach this result. Check values and reopen the saved review.",false)
		return
	actual.clear()
	limit.clear()
	minutes.clear()
	minutes.placeholder_text="Optional"
	outcome.select(0)
	used.select(0)
	preview()
	show_observations()
	notify("Result saved separately. Original review preserved.",true)
	right.scroll_vertical=0

func show_observations():
	readings=Review.observations(path,doc,link)
	results.clear()
	results.visible=not readings.is_empty()
	recorded_band.visible=results.visible
	detail.text="No results recorded."
	for i in range(readings.size()):
		results.add_item("Result %d    %s UTC"%[readings.size()-i,readings[i].saved])
	if not readings.is_empty():
		display_observation(0)

func display_observation(index:int):
	var item:Dictionary=readings[index]
	detail.text=Review.result_line(doc,item)
	var reading:=Review.compare(doc,int(item.actual),int(item.tolerance))
	recorded_band.update_reading(reading,int(item.tolerance))
	detail.add_theme_color_override("font_color",app.ALERT if reading.excess>0 else app.INK)
