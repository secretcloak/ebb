find_package(Python 3.10 REQUIRED COMPONENTS Interpreter Development.Module)
execute_process(COMMAND "${Python_EXECUTABLE}" -m nanobind --cmake_dir
  OUTPUT_STRIP_TRAILING_WHITESPACE OUTPUT_VARIABLE nanobind_ROOT)
find_package(nanobind CONFIG REQUIRED)

nanobind_add_module(_engine NB_STATIC src/bindings.cpp src/network_bindings.cpp src/group_bindings.cpp)
target_link_libraries(_engine PRIVATE ebb_engine)
install(TARGETS _engine LIBRARY DESTINATION ebb)
