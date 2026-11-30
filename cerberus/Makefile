CONTROL_CENTER_SRC = legacy/control_center

control_center: main.o io.o temperature.o gpio.o thermistor.o
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread $^ -o $@ -lm
temperature.o: $(CONTROL_CENTER_SRC)/temperature.c $(CONTROL_CENTER_SRC)/temperature.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@
io.o: src/io.c include/io.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c src/io.c -o io.o
gpio.o: src/gpio.c include/gpio.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c src/gpio.c -o gpio.o
thermistor.o: $(CONTROL_CENTER_SRC)/thermistor.c $(CONTROL_CENTER_SRC)/thermistor.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@
main.o: $(CONTROL_CENTER_SRC)/main.c $(CONTROL_CENTER_SRC)/temperature.h $(CONTROL_CENTER_SRC)/thermistor.h include/io.h include/gpio.h
	gcc -std=c11 -Wall -Wextra -Wpedantic -pthread -Iinclude -c $< -o $@

# Optional camera capture, called from C through include/camera.h.
# The default control_center target remains unchanged.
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

$(CAMERA_BUILD)/camera.o: src/camera.cpp include/camera.h | camera-check $(CAMERA_BUILD)
	$(CAMERA_CXX) -std=c++20 -Wall -Wextra -Wpedantic -pthread $(CAMERA_CPPFLAGS) -c $< -o $@

$(CAMERA_BUILD)/acquire_frame.o: src/acquire_frame.c include/acquire_frame.h include/camera.h | $(CAMERA_BUILD)
	$(CAMERA_CC) -std=c11 -Wall -Wextra -Wpedantic -Iinclude -c $< -o $@

$(CAMERA_BUILD)/acquire_frame_main.o: experiments/acquire_frame_main.c include/camera.h | $(CAMERA_BUILD)
	$(CAMERA_CC) -std=c11 -Wall -Wextra -Wpedantic -Iinclude -c $< -o $@

$(CAMERA_BUILD)/cerberus.o: src/cerberus.c include/gpio.h include/acquire_frame.h include/camera.h include/io.h | $(CAMERA_BUILD)
	$(CAMERA_CC) -std=c11 -Wall -Wextra -Wpedantic -Iinclude -c $< -o $@

$(CAMERA_BUILD)/gpio.o: src/gpio.c include/gpio.h | $(CAMERA_BUILD)
	$(CAMERA_CC) -std=c11 -Wall -Wextra -Wpedantic -Iinclude -c $< -o $@

$(CAMERA_BUILD)/io.o: src/io.c include/io.h | $(CAMERA_BUILD)
	$(CAMERA_CC) -std=c11 -Wall -Wextra -Wpedantic -Iinclude -c $< -o $@

acquire_frame: $(CAMERA_BUILD)/acquire_frame_main.o $(CAMERA_BUILD)/camera.o
	$(CAMERA_CXX) -pthread $^ $(CAMERA_LIBS) -o $@

# Build and run from cerberus/: make cerberus; ./cerberus [output.ppm]
cerberus: $(CAMERA_BUILD)/cerberus.o $(CAMERA_BUILD)/io.o $(CAMERA_BUILD)/gpio.o $(CAMERA_BUILD)/acquire_frame.o $(CAMERA_BUILD)/camera.o
	$(CAMERA_CXX) -pthread $^ $(CAMERA_LIBS) -o $@

camera-clean:
	rm -f $(CAMERA_BUILD)/camera.o $(CAMERA_BUILD)/acquire_frame.o $(CAMERA_BUILD)/acquire_frame_main.o $(CAMERA_BUILD)/cerberus.o $(CAMERA_BUILD)/gpio.o $(CAMERA_BUILD)/io.o acquire_frame cerberus
