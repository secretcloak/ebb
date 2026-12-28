cmake_minimum_required(VERSION 3.22)
project(ebb VERSION 0.1.0 LANGUAGES CXX)

option(EBB_BUILD_TESTS "Build the C++ unit tests" ON)
option(EBB_BUILD_PYTHON "Build the Python extension module" OFF)
option(EBB_SANITIZE "Build with address and undefined-behaviour sanitizers" OFF)
option(EBB_WERROR "Treat compiler warnings as errors" OFF)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(ebb_options INTERFACE)
if(MSVC)
  target_compile_options(ebb_options INTERFACE /W4 $<$<BOOL:${EBB_WERROR}>:/WX>)
else()
  # Contracted multiply-adds change the last bit of a result between machines. The engine promises
  # the same output everywhere, so they stay off.
  target_compile_options(ebb_options INTERFACE
    -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wno-sign-conversion -ffp-contract=off
    $<$<BOOL:${EBB_WERROR}>:-Werror>)
endif()
if(EBB_SANITIZE)
  target_compile_options(ebb_options INTERFACE -fsanitize=address,undefined -fno-sanitize-recover=all)
  target_link_options(ebb_options INTERFACE -fsanitize=address,undefined)
endif()

add_subdirectory(engine)

if(EBB_BUILD_PYTHON)
  add_subdirectory(python)
endif()
if(EMSCRIPTEN)
  add_subdirectory(web)
endif()
