// Headless mGBA host: runs a GBA ROM with no window and loads a Lua script
// (tools/mgba/bridge.lua) into libmgba's scripting context, so the TCP bridge
// works without mgba-qt's GUI-only "Tools > Scripting" step.
#include <mgba/flags.h>
#include <mgba/core/core.h>
#include <mgba/core/log.h>
#include <mgba/core/scripting.h>
#include <mgba/script/context.h>
#include <mgba/internal/script/lua.h>
#include <mgba-util/vfs.h>

#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static volatile sig_atomic_t running = 1;

static void onSignal(int sig) {
	(void) sig;
	running = 0;
}

static void logStderr(struct mLogger* logger, int category, enum mLogLevel level, const char* format, va_list args) {
	(void) logger;
	int wanted = mLOG_FATAL | mLOG_ERROR | mLOG_WARN;
	if (!strcmp(mLogCategoryName(category), "Scripting")) {
		wanted |= mLOG_INFO;
	}
	if (!(level & wanted)) {
		return;
	}
	fprintf(stderr, "[%s] ", mLogCategoryName(category));
	vfprintf(stderr, format, args);
	fputc('\n', stderr);
}

static void usage(const char* argv0) {
	fprintf(stderr, "usage: %s [--sav FILE] [--fast] ROM SCRIPT.lua\n", argv0);
}

int main(int argc, char** argv) {
	const char* savPath = NULL;
	const char* romPath = NULL;
	const char* scriptPath = NULL;
	int fast = 0;
	for (int i = 1; i < argc; ++i) {
		if (!strcmp(argv[i], "--sav") && i + 1 < argc) {
			savPath = argv[++i];
		} else if (!strcmp(argv[i], "--fast")) {
			fast = 1;
		} else if (!romPath) {
			romPath = argv[i];
		} else if (!scriptPath) {
			scriptPath = argv[i];
		} else {
			usage(argv[0]);
			return 2;
		}
	}
	if (!romPath || !scriptPath) {
		usage(argv[0]);
		return 2;
	}

	struct mLogger logger = { .log = logStderr };
	mLogSetDefaultLogger(&logger);

	struct mCore* core = mCoreFind(romPath);
	if (!core || !core->init(core)) {
		fprintf(stderr, "could not create core for %s\n", romPath);
		return 1;
	}
	mCoreInitConfig(core, NULL);

	unsigned w, h;
	core->desiredVideoDimensions(core, &w, &h);
	color_t* video = calloc((size_t) w * h, sizeof(color_t));
	core->setVideoBuffer(core, video, w);

	if (!mCoreLoadFile(core, romPath)) {
		fprintf(stderr, "could not load ROM %s\n", romPath);
		return 1;
	}
	// Never autoload the .sav next to the ROM: that is the user's real save.
	if (savPath) {
		struct VFile* vf = VFileOpen(savPath, O_RDWR);
		if (!vf || !core->loadSave(core, vf)) {
			fprintf(stderr, "could not load save %s\n", savPath);
			return 1;
		}
	}
	core->reset(core);

	struct mScriptContext ctx;
	mScriptContextInit(&ctx);
	mScriptContextAttachStdlib(&ctx);
	mScriptContextAttachSocket(&ctx);
	mScriptContextAttachLogger(&ctx, &logger);
	struct mScriptEngineContext* lua = mScriptContextRegisterEngine(&ctx, mSCRIPT_ENGINE_LUA);
	mScriptContextAttachCore(&ctx, core);
	struct VFile* script = VFileOpen(scriptPath, O_RDONLY);
	if (!script) {
		fprintf(stderr, "could not open script %s\n", scriptPath);
		return 1;
	}
	// mScriptContextLoadFile only compiles in 0.10; the chunk must be run explicitly.
	if (!lua->load(lua, scriptPath, script) || !lua->run(lua)) {
		fprintf(stderr, "script error: %s\n", lua->getError(lua));
		return 1;
	}
	script->close(script);

	signal(SIGINT, onSignal);
	signal(SIGTERM, onSignal);

	const long frameNs = 1000000000L * 280896 / 16777216; // GBA frame ~16.74 ms
	struct timespec next;
	clock_gettime(CLOCK_MONOTONIC, &next);
	while (running) {
		core->runFrame(core);
		// libmgba 0.10 leaves frame callbacks (which also poll Lua sockets) to the frontend.
		mScriptContextTriggerCallback(&ctx, "frame");
		if (fast) {
			continue;
		}
		next.tv_nsec += frameNs;
		while (next.tv_nsec >= 1000000000L) {
			next.tv_nsec -= 1000000000L;
			++next.tv_sec;
		}
		clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
	}

	mScriptContextDetachCore(&ctx);
	mScriptContextDeinit(&ctx);
	core->deinit(core);
	free(video);
	return 0;
}
