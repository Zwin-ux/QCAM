extends SceneTree
## Run after importing desktop. Supply an unused absolute PNG filename.
func _initialize():
	var args:=OS.get_cmdline_user_args()
	if args.size()!=1 or not args[0].is_absolute_path() or FileAccess.file_exists(args[0]):
		printerr("Choose a new absolute path for the film mark.")
		quit(1)
		return
	var im:Image=load("res://cutter.svg").get_image()
	im.clear_mipmaps()
	im.resize(256,256,Image.INTERPOLATE_LANCZOS)
	quit(im.save_png(args[0]))
