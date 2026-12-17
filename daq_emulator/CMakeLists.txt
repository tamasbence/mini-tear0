cmake_minimum_required(VERSION 3.16)
project(daq_emulator VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

option(DAQ_BUILD_TESTS "Build unit tests (fetches GoogleTest)" ON)

add_library(daq_core
  src/config.cpp
  src/detector.cpp
  src/helix.cpp
  src/truth_pool.cpp
  src/simulation.cpp
  src/faults.cpp
  src/raw_format.cpp
  src/atomic_file.cpp
  src/options.cpp
  src/emulator.cpp
)
target_include_directories(daq_core PUBLIC src)
target_compile_options(daq_core PRIVATE -Wall -Wextra -Wpedantic)
target_compile_definitions(daq_core PUBLIC DAQ_EMULATOR_VERSION="${PROJECT_VERSION}")

add_executable(daq-emulator src/main.cpp)
target_link_libraries(daq-emulator PRIVATE daq_core)
install(TARGETS daq-emulator RUNTIME DESTINATION bin)

if(DAQ_BUILD_TESTS)
  include(FetchContent)
  FetchContent_Declare(
    googletest
    URL https://github.com/google/googletest/archive/refs/tags/v1.14.0.tar.gz
    URL_HASH SHA256=8ad598c73ad796e0d8280b082cebd82a630d73e73cd3c70057938a6501bba5d7
    DOWNLOAD_EXTRACT_TIMESTAMP TRUE
  )
  set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
  FetchContent_MakeAvailable(googletest)

  enable_testing()
  add_executable(daq_tests
    tests/test_config.cpp
    tests/test_helix.cpp
    tests/test_truth_pool.cpp
    tests/test_simulation.cpp
    tests/test_faults.cpp
    tests/test_raw_format.cpp
    tests/test_atomic_file.cpp
    tests/test_pacer.cpp
    tests/test_options.cpp
    tests/test_emulator.cpp
  )
  target_link_libraries(daq_tests PRIVATE daq_core GTest::gtest_main)
  target_compile_definitions(daq_tests PRIVATE
    DETECTOR_YAML="${CMAKE_CURRENT_SOURCE_DIR}/../formats/detector.yaml")
  include(GoogleTest)
  gtest_discover_tests(daq_tests)
endif()
