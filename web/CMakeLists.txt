# The engine as one JavaScript module with its WebAssembly file next to it.
add_executable(ebb_web src/site.cpp src/grid.cpp)
target_link_libraries(ebb_web PRIVATE ebb_engine ebb_options)
set_target_properties(ebb_web PROPERTIES OUTPUT_NAME ebb SUFFIX .js)
target_link_options(ebb_web PRIVATE
  -sMODULARIZE -sEXPORT_ES6 -sENVIRONMENT=web,worker,node -sALLOW_MEMORY_GROWTH -sFILESYSTEM=0
  -sEXPORTED_RUNTIME_METHODS=HEAPU8,HEAPF64 -sEXPORTED_FUNCTIONS=_malloc,_free --no-entry
)

# Everything the demo needs, ready to be served from any folder.
set(EBB_SITE ${CMAKE_CURRENT_BINARY_DIR}/site)
add_custom_target(ebb_site ALL
  COMMAND ${CMAKE_COMMAND} -E copy_directory ${CMAKE_CURRENT_SOURCE_DIR}/site ${EBB_SITE}
  COMMAND ${CMAKE_COMMAND} -E copy $<TARGET_FILE:ebb_web> $<TARGET_FILE_DIR:ebb_web>/ebb.wasm
          ${CMAKE_CURRENT_SOURCE_DIR}/data/grid.json
          ${PROJECT_SOURCE_DIR}/data/replays/azure-2024.ebbr ${PROJECT_SOURCE_DIR}/checker/check.js
          ${PROJECT_SOURCE_DIR}/checker/seal.js ${PROJECT_SOURCE_DIR}/checker/seal.wasm ${EBB_SITE}
  VERBATIM
)
add_dependencies(ebb_site ebb_web)
