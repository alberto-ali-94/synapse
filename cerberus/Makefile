.DEFAULT_GOAL := cerberus

CONTROL_CENTER_SRC = legacy/control_center
CSI_CAMERA_SRC = legacy/csi_camera

control_center: main.o io.o temperature.o gpio.o thermistor.o
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread $^ -o $@ -lm
temperature.o: $(CONTROL_CENTER_SRC)/temperature.c $(CONTROL_CENTER_SRC)/temperature.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@
io.o: $(CONTROL_CENTER_SRC)/io.c include/io.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@
gpio.o: $(CONTROL_CENTER_SRC)/gpio.c include/gpio.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@
thermistor.o: $(CONTROL_CENTER_SRC)/thermistor.c $(CONTROL_CENTER_SRC)/thermistor.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@
main.o: $(CONTROL_CENTER_SRC)/main.c $(CONTROL_CENTER_SRC)/temperature.h $(CONTROL_CENTER_SRC)/thermistor.h include/io.h include/gpio.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@

# Build the SONOFF ONVIF/RTSP prototype.
cerberus: src/cerberus.c src/camera_config.c src/ffmpeg_video.c src/io.c src/child_process.c src/shutdown_signals.c src/archive_manager.c src/buf_seg_mgr.c \
          include/camera_config.h include/ffmpeg_video.h include/io.h include/child_process.h include/shutdown_signals.h include/archive_manager.h include/buf_seg_mgr.h Makefile
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -Wall -Wextra -Wpedantic -Iinclude $(filter %.c,$^) $(LDFLAGS) -o $@ $(LDLIBS)

# Optional camera capture, called from C through include/camera.h.
CAMERA_CC = gcc
CAMERA_CXX = g++
CAMERA_CPPFLAGS = -Iinclude $(shell pkg-config --cflags libcamera)
CAMERA_LIBS = $(shell pkg-config --libs libcamera)
CAMERA_BUILD = build/camera

.PHONY: camera-check camera-clean
camera-check:
	@pkg-config --exists libcamera || { echo "Install libcamera-dev and pkg-config first."; exit 1; }

$(CAMERA_BUILD):
	mkdir -p $(CAMERA_BUILD)

$(CAMERA_BUILD)/camera.o: $(CSI_CAMERA_SRC)/camera.cpp include/camera.h | camera-check $(CAMERA_BUILD)
	$(CAMERA_CXX) -std=c++20 -Wall -Wextra -Wpedantic -pthread $(CAMERA_CPPFLAGS) -c $< -o $@

$(CAMERA_BUILD)/acquire_frame.o: $(CSI_CAMERA_SRC)/acquire_frame.c include/acquire_frame.h include/camera.h | $(CAMERA_BUILD)
	$(CAMERA_CC) -std=c11 -Wall -Wextra -Wpedantic -Iinclude -c $< -o $@

$(CAMERA_BUILD)/acquire_frame_main.o: experiments/acquire_frame_main.c include/camera.h | $(CAMERA_BUILD)
	$(CAMERA_CC) -std=c11 -Wall -Wextra -Wpedantic -Iinclude -c $< -o $@

acquire_frame: $(CAMERA_BUILD)/acquire_frame_main.o $(CAMERA_BUILD)/camera.o
	$(CAMERA_CXX) -pthread $^ $(CAMERA_LIBS) -o $@

camera-clean:
	rm -f $(CAMERA_BUILD)/camera.o $(CAMERA_BUILD)/acquire_frame.o $(CAMERA_BUILD)/acquire_frame_main.o acquire_frame
