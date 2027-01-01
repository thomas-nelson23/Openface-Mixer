# Openface Mixer — common developer tasks. Run `make help`.
CC      ?= cc
CFLAGS  ?= -O2 -Wall -Wextra -Wno-unused-parameter
PW_FLAGS = $(shell pkg-config --cflags --libs libpipewire-0.3 libusb-1.0)
ENGINE   = engine/openface-mixer-engine
RECORDER = engine/openface-mixer-recorder

.PHONY: all engine test-routing test-desktop-audio run run-engine test lint install uninstall clean help

all: engine ## Build everything (just the engine; the GUI is plain Python)

engine: $(ENGINE) $(RECORDER) ## Build the C mixer engine and the recorder

ENGINE_SRC = engine/openface-mixer-engine.c engine/backend_digiface.c engine/digiface_usb.c \
	     engine/fireface_fw.c engine/fireface_usb.c engine/babyface.c engine/babyface_hwdep.c \
	     engine/babyface_pro.c engine/hdspe.c engine/matrix_file.c
ENGINE_HDR = engine/backend.h engine/digiface_usb.h engine/fireface_fw.h engine/fireface_usb.h \
	     engine/babyface_hwdep.h engine/babyface_meters.h engine/hdspe.h engine/matrix_file.h \
	     engine/shm_layout.h

$(ENGINE): $(ENGINE_SRC) $(ENGINE_HDR)
	$(CC) $(CFLAGS) $(LDFLAGS) -pthread -o $@ $(ENGINE_SRC) $(PW_FLAGS) -lm

# The recorder writes FLAC as well as WAV when libFLAC's headers are there; without them it is
# built for WAV alone (`openface-mixer-recorder --formats` says which). It loads the library when
# it needs it, so only the headers' flags are used. FLAC_STAMP holds the libFLAC version of the
# last build and changes only with it: installing or upgrading libFLAC rebuilds the recorder.
FLAC_VERSION := $(or $(shell pkg-config --modversion flac 2>/dev/null),none)
FLAC_FLAGS = $(if $(filter none,$(FLAC_VERSION)),,-DHAVE_FLAC $(shell pkg-config --cflags flac))
FLAC_STAMP = engine/.recorder-flac

.PHONY: FORCE
$(FLAC_STAMP): FORCE
	@[ "$$(cat $@ 2>/dev/null)" = "$(FLAC_VERSION)" ] || echo "$(FLAC_VERSION)" > $@

$(RECORDER): engine/openface-mixer-recorder.c engine/true_peak.h $(FLAC_STAMP)
	$(CC) $(CFLAGS) $(LDFLAGS) -pthread -o $@ $< $(shell pkg-config --cflags --libs libpipewire-0.3) $(FLAC_FLAGS) -ldl -lm

test-routing: ## Test the engine's desktop routing on private PipeWire (needs PipeWire's JACK)
	CC="$(CC)" python3 tests/run_routing_test.py

test-desktop-audio: ## Test desktop sink/source routing on private PipeWire
	CC="$(CC)" python3 -m tests.test_desktop_split_integration

run: engine ## Run the GUI from the source tree (starts the local engine build if none is running)
	python3 -m openface_mixer

run-engine: engine ## Run the engine in the foreground (stop the systemd service first; DEVICE=babyface|babyfacepro|ff802|ufxfw|ff802usb|ucx2|ufx|ufx2|ufx3|ufxplus|ff800|ff400|raydat|aio|aiopro|aes)
	./$(ENGINE) --device $(or $(DEVICE),digiface)

test: ## Run the unit tests (no audio hardware or display needed)
	python3 -m unittest discover -s tests -t . -v
	$(CC) $(CFLAGS) -o tests/test_digiface_usb tests/test_digiface_usb.c engine/digiface_usb.c \
		engine/backend_digiface.c $(shell pkg-config --cflags libusb-1.0) -lm
	./tests/test_digiface_usb
	$(CC) $(CFLAGS) -o tests/test_fireface_fw tests/test_fireface_fw.c engine/fireface_fw.c -lm
	./tests/test_fireface_fw
	$(CC) $(CFLAGS) -o tests/test_fireface_usb tests/test_fireface_usb.c engine/fireface_usb.c \
		engine/fireface_fw.c -lm
	./tests/test_fireface_usb
	$(CC) $(CFLAGS) -o tests/test_hdspe tests/test_hdspe.c engine/hdspe.c -lm
	./tests/test_hdspe
	$(CC) $(CFLAGS) -o tests/test_babyface_pro tests/test_babyface_pro.c -lm
	./tests/test_babyface_pro
	$(CC) $(CFLAGS) -o tests/test_babyface tests/test_babyface.c engine/babyface_hwdep.c \
		$(shell pkg-config --cflags --libs libusb-1.0) -lm
	./tests/test_babyface
	$(CC) $(CFLAGS) -o tests/test_babyface_hwdep tests/test_babyface_hwdep.c -lm
	./tests/test_babyface_hwdep
	$(CC) $(CFLAGS) -o tests/test_matrix_file tests/test_matrix_file.c engine/matrix_file.c -lm
	./tests/test_matrix_file
	$(CC) $(CFLAGS) -o tests/test_true_peak tests/test_true_peak.c -lm
	./tests/test_true_peak
	$(CC) $(CFLAGS) -pthread -o tests/test_engine_loop tests/test_engine_loop.c \
		$(filter-out engine/openface-mixer-engine.c,$(ENGINE_SRC)) $(PW_FLAGS) -lm
	./tests/test_engine_loop

lint: ## Byte-compile and run pyflakes (syntax errors, unused imports, undefined names)
	python3 -m compileall -q openface_mixer tests
	python3 -m pyflakes openface_mixer tests

install: ## Install for the current user (~/.local, or PREFIX=...). Packages: DESTDIR=... PREFIX=/usr
	./scripts/install.sh

uninstall: ## Remove the user install (keeps saved mixes)
	./scripts/uninstall.sh

clean: ## Remove build output
	rm -f $(ENGINE) $(RECORDER) $(FLAC_STAMP) tests/test_digiface_usb tests/test_fireface_fw tests/test_fireface_usb tests/test_hdspe \
		tests/test_matrix_file tests/test_true_peak tests/test_engine_loop tests/test_babyface_pro \
		tests/test_babyface tests/test_babyface_hwdep
	find . -name __pycache__ -prune -exec rm -rf {} +

help: ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-11s %s\n", $$1, $$2}'
