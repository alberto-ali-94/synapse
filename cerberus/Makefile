.DEFAULT_GOAL := cerberus
.DELETE_ON_ERROR:

C11_FLAGS := -std=c11 -Wall -Wextra -Wpedantic
CORE := core/cerberus_config core/child_process core/shutdown_signals core/io
VIDEO := video/ffmpeg_video video/segment_buffer
STORE := storage/event_store storage/event_delivery storage/recognition_recovery
STORAGE := storage/archive_manager $(STORE)
METADATA := metadata/metadata_validator
NETWORK := network/upload_client

# The recorder and uploader have separate entry points. Only the uploader uses HTTPS.
APP_OBJECTS := $(addprefix build/,$(addsuffix .o,cerberus $(CORE) core/uploader_notification $(VIDEO) $(STORAGE) $(METADATA)))
UPLOADER := cerberus_uploader core/cerberus_config core/shutdown_signals storage/archive_manager \
            storage/event_store storage/event_delivery $(NETWORK)
UPLOADER_OBJECTS := $(addprefix build/,$(addsuffix .o,$(UPLOADER)))
CLI_OBJECTS := build/tests/upload_client_cli.o build/$(NETWORK).o
METADATA_TEST_OBJECTS := build/tests/test_metadata_validator.o build/metadata/metadata_validator.o
STORE_TEST_OBJECTS := build/tests/test_event_store.o build/core/child_process.o $(addprefix build/,$(addsuffix .o,$(STORE)))
TEST_OBJECTS := $(METADATA_TEST_OBJECTS) $(STORE_TEST_OBJECTS)
TEST_BINS := bin/test_metadata_validator bin/test_event_store
NOTIFICATION_TEST_OBJECTS := build/tests/test_uploader_notification.o build/tests/uploader_notification.o
OBJECTS := $(sort $(APP_OBJECTS) $(UPLOADER_OBJECTS) $(CLI_OBJECTS) $(TEST_OBJECTS) $(NOTIFICATION_TEST_OBJECTS))
PROGRAMS := bin/cerberus bin/cerberus_uploader bin/upload_client
DEPS := $(OBJECTS:.o=.d)

.PHONY: cerberus cerberus_uploader upload_client test test-metadata test-event-store test-notification clean
cerberus: bin/cerberus
cerberus_uploader: bin/cerberus_uploader
upload_client: bin/upload_client
test: test-metadata test-event-store
test-notification: bin/test_uploader_notification
	./bin/test_uploader_notification
test-event-store: bin/test_event_store
	./bin/test_event_store
test-metadata: bin/test_metadata_validator
	./bin/test_metadata_validator

bin/cerberus: $(APP_OBJECTS)
bin/cerberus_uploader: $(UPLOADER_OBJECTS)
bin/upload_client: $(CLI_OBJECTS)
bin/test_uploader_notification: $(NOTIFICATION_TEST_OBJECTS)
bin/test_metadata_validator: $(METADATA_TEST_OBJECTS)
bin/test_event_store: $(STORE_TEST_OBJECTS)
bin/test_event_store: LIBS := -lsqlite3 -pthread
build/tests/test_event_store.o: C11_FLAGS += -pthread
bin/cerberus: LIBS := -lcurl -lcjson -lm -lsqlite3
bin/cerberus_uploader: LIBS := -lcurl -lsqlite3
bin/upload_client: LIBS := -lcurl
bin/test_metadata_validator: LIBS := -lcjson -lm

$(PROGRAMS) $(TEST_BINS) bin/test_uploader_notification:
	@mkdir -p $(@D)
	$(CC) $(CFLAGS) $(LDFLAGS) $^ -o $@ $(LIBS) $(LDLIBS)

define compile_c
	@mkdir -p $(@D)
	$(CC) $(CPPFLAGS) -Iinclude $(CFLAGS) $(C11_FLAGS) -MMD -MP -c $< -o $@
endef

$(sort $(APP_OBJECTS) $(UPLOADER_OBJECTS)): build/%.o: src/%.c Makefile
	$(compile_c)

# Use a separate sender object so the test cannot address the live socket.
$(NOTIFICATION_TEST_OBJECTS): override CPPFLAGS += -DUPLOADER_SOCKET_PATH='"uploader.sock"'
build/tests/uploader_notification.o: src/core/uploader_notification.c Makefile
	$(compile_c)

$(filter build/tests/%,$(TEST_OBJECTS) $(CLI_OBJECTS)) build/tests/test_uploader_notification.o: build/%.o: %.c Makefile
	$(compile_c)

clean:
	$(RM) $(OBJECTS) $(DEPS) $(PROGRAMS) $(TEST_BINS) bin/test_uploader_notification

-include $(DEPS)
