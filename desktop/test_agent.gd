extends SceneTree
## Headless test peer. Uses the same connection, reader and controls as the app.
var app
var session
var until:int
var marker:String

func _initialize():
	call_deferred("start")

func start():
	marker=OS.get_cmdline_user_args()[0]
	app=preload("res://main.tscn").instantiate()
	app.setup.base="user://qa_agent_%d"%Time.get_ticks_usec()
	app.logbook.base=app.setup.base
	root.add_child(app)
	await process_frame
	var v=app.part_view
	v.home.example(0)
	v.cutters.open()
	v.cutters.import_json(ProjectSettings.globalize_path("res://../examples/motion-library.json"))
	v.planner.open()
	v.planner.toggle_box()
	session=v.canvas.agent
	var error:String=session.begin(false)
	if not error.is_empty():
		printerr(error)
		quit(1)
		return
	var file:=FileAccess.open(marker,FileAccess.WRITE)
	file.store_string(session.folder)
	file.close()
	until=Time.get_ticks_msec()+120000
	while not FileAccess.file_exists(marker+".stop") and Time.get_ticks_msec()<until:
		await create_timer(0.1).timeout
	session.end_session()
	app.queue_free()
	await process_frame
	quit()
