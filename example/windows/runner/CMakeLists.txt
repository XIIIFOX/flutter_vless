cmake_minimum_required(VERSION 3.14)
project(runner LANGUAGES CXX)

# Both launchers use the same Flutter project, plugins and runtime. Windows
# handles elevation before the VPN launcher enters wWinMain.
function(add_example_runner runner execution_level)
  configure_file("runner.exe.manifest.in"
    "${CMAKE_CURRENT_BINARY_DIR}/${runner}.exe.manifest" @ONLY)

  add_executable(${runner} WIN32
    "flutter_window.cpp"
    "main.cpp"
    "utils.cpp"
    "win32_window.cpp"
    "${FLUTTER_MANAGED_DIR}/generated_plugin_registrant.cc"
    "Runner.rc"
  )

  # Runner.rc embeds the complete manifest as resource 1. Do not generate
  # a second, default asInvoker manifest at link time.
  if(MSVC)
    target_link_options(${runner} PRIVATE "/MANIFEST:NO")
  endif()

  apply_standard_settings(${runner})
  target_compile_definitions(${runner} PRIVATE
    "FLUTTER_VERSION=\"${FLUTTER_VERSION}\""
    "FLUTTER_VERSION_MAJOR=${FLUTTER_VERSION_MAJOR}"
    "FLUTTER_VERSION_MINOR=${FLUTTER_VERSION_MINOR}"
    "FLUTTER_VERSION_PATCH=${FLUTTER_VERSION_PATCH}"
    "FLUTTER_VERSION_BUILD=${FLUTTER_VERSION_BUILD}"
    "RUNNER_NAME=\"${runner}\""
    "RUNNER_MANIFEST=\"${runner}.exe.manifest\""
    "NOMINMAX"
  )
  target_link_libraries(${runner} PRIVATE flutter flutter_wrapper_app dwmapi.lib shcore.lib)
  target_include_directories(${runner} PRIVATE "${CMAKE_SOURCE_DIR}" "${CMAKE_CURRENT_BINARY_DIR}")
  add_dependencies(${runner} flutter_assemble)
endfunction()

# Keep Flutter's standard command-line launch target usable without UAC.
add_example_runner(${BINARY_NAME} asInvoker)
add_example_runner(${BINARY_NAME}_vpn requireAdministrator)
