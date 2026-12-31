// Finder entry point for a local source checkout and two existing Python runtimes.
#import <Cocoa/Cocoa.h>
#include <dlfcn.h>
#include <sys/stat.h>
#include <string.h>

static int unavailable(int argc) {
    const char *message = "Create Mill needs its original local runtimes. Rebuild the app in a new folder from the verified source.";
    fprintf(stderr, "%s\n", message);
    if (argc == 1) {
        [NSApplication sharedApplication];
        NSAlert *alert = [[NSAlert alloc] init];
        alert.messageText = @"Unable to launch Create Mill";
        alert.informativeText = [NSString stringWithUTF8String:message];
        [alert runModal];
    }
    return 1;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        umask(0077);
        NSBundle *bundle = NSBundle.mainBundle;
        NSString *base = bundle.bundlePath.stringByDeletingLastPathComponent;
        NSString *script = [bundle.resourcePath stringByAppendingPathComponent:@"App/launch.py"];
        NSString *cfg = [bundle pathForResource:@"runtimes" ofType:@"plist"];
        NSDictionary *paths = [NSDictionary dictionaryWithContentsOfFile:cfg];
        NSMutableArray *entries = [NSMutableArray array];
        for (NSString *key in @[@"python", @"reader", @"library"]) {
            NSString *relative = paths[key];
            if (![relative isKindOfClass:NSString.class] || relative.isAbsolutePath)
                return unavailable(argc);
            NSString *path = [base stringByAppendingPathComponent:relative];
            // The app can still open Inventory and explain how to repair the reader.
            if (![key isEqualToString:@"reader"] &&
                ![NSFileManager.defaultManager isReadableFileAtPath:path]) return unavailable(argc);
            [entries addObject:path];
        }
        if (![NSFileManager.defaultManager isReadableFileAtPath:script]) return unavailable(argc);
        void *handle = dlopen([entries[2] fileSystemRepresentation], RTLD_NOW | RTLD_GLOBAL);
        if (!handle) return unavailable(argc);
        int (*run)(int, char **) = dlsym(handle, "Py_BytesMain");
        // Diagnostics should not steal focus or leave extra Dock entries.
        // An ordinary Finder launch always uses the native platform.
        bool diagnostic = false;
        for (int i = 1; i < argc; ++i) {
            if (!strcmp(argv[i], "--")) break;
            if (!strcmp(argv[i], "--smoke") || !strcmp(argv[i], "--check")) diagnostic = true;
        }
        const char *platform = diagnostic ? "offscreen" : "cocoa";
        if (!run || setenv("QT_QPA_PLATFORM", platform, 1)) return unavailable(argc);
        // An optional public library is only a starting folder for the Examples menu.
        // The runtime still verifies each selected input. Explicit CLI options take priority.
        NSString *examples = paths[@"examples"];
        NSString *folder = nil;
        if ([examples isKindOfClass:NSString.class] && examples.length && !examples.isAbsolutePath) {
            NSString *candidate = [base stringByAppendingPathComponent:examples];
            BOOL isDirectory = NO;
            if ([NSFileManager.defaultManager fileExistsAtPath:candidate isDirectory:&isDirectory] && isDirectory)
                folder = candidate.stringByStandardizingPath;
        }
        char **args = calloc((size_t)argc + 8, sizeof(*args));
        if (!args) return 1;
        int n = 0;
        args[n++] = (char *)[entries[0] fileSystemRepresentation];
        args[n++] = "-I";
        args[n++] = "-B";
        args[n++] = (char *)script.fileSystemRepresentation;
        args[n++] = "--reader-python";
        args[n++] = (char *)[entries[1] fileSystemRepresentation];
        if (folder) {
            args[n++] = "--mill-library";
            args[n++] = (char *)folder.fileSystemRepresentation;
        }
        for (int i = 1; i < argc; i++) args[n++] = argv[i];
        int result = run(n, args);
        free(args);
        return result;
    }
}
