add_library(ebb_engine STATIC
  src/battery.cpp
  src/bids.cpp
  src/building.cpp
  src/controller.cpp
  src/fleet.cpp
  src/group.cpp
  src/hardware.cpp
  src/histogram.cpp
  src/horizon.cpp
  src/market.cpp
  src/math.cpp
  src/network.cpp
  src/planner.cpp
  src/random.cpp
  src/replay.cpp
  src/server.cpp
  src/settings.cpp
  src/sharing.cpp
  src/site.cpp
  src/site_controller.cpp
  src/site_planner.cpp
  src/training.cpp
)
target_include_directories(ebb_engine PUBLIC include)
target_link_libraries(ebb_engine PRIVATE ebb_options)
if(NOT EMSCRIPTEN)
  find_package(Threads REQUIRED)
  target_link_libraries(ebb_engine PUBLIC Threads::Threads)
endif()
target_compile_definitions(ebb_engine PUBLIC EBB_VERSION="${PROJECT_VERSION}")

if(EBB_BUILD_TESTS)
  enable_testing()
  add_executable(ebb_tests
    tests/battery_test.cpp
    tests/bids_test.cpp
    tests/building_test.cpp
    tests/controller_test.cpp
    tests/fleet_test.cpp
    tests/group_test.cpp
    tests/horizon_test.cpp
    tests/main.cpp
    tests/market_test.cpp
    tests/math_test.cpp
    tests/network_test.cpp
    tests/planner_test.cpp
    tests/random_test.cpp
    tests/replay_test.cpp
    tests/server_test.cpp
    tests/settings_test.cpp
    tests/sharing_test.cpp
    tests/site_planner_test.cpp
    tests/site_test.cpp
    tests/training_test.cpp
  )
  target_include_directories(ebb_tests SYSTEM PRIVATE third_party)
  target_link_libraries(ebb_tests PRIVATE ebb_engine ebb_options)
  if(EMSCRIPTEN)
    target_compile_options(ebb_tests PRIVATE -fexceptions)
    # Some tests keep several fleets on the stack, which has only 64 KB unless told otherwise.
    target_link_options(ebb_tests PRIVATE -fexceptions -sALLOW_MEMORY_GROWTH -sEXIT_RUNTIME
      -sSTACK_SIZE=1MB)
  endif()
  add_test(NAME engine COMMAND ebb_tests)
endif()
