# DeadBallZone.exe: the player's program (builds the game from their disc, then plays).
# Standalone (no game C, no disc): build it with the cmake-clang-v1 pack or MSYS2 MINGW64:
#   cmake -S launcher -B build-launcher -G Ninja -DCMAKE_BUILD_TYPE=Release
#   cmake --build build-launcher
cmake_minimum_required(VERSION 3.20)
project(DeadBallZoneLauncher LANGUAGES C RC)

if(NOT WIN32)
    message(FATAL_ERROR "DeadBallZone.exe is a Windows program (Win32 API).")
endif()

# Version info (file properties) from the game's VERSION file.
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/../VERSION" DBZ_VERSION LIMIT_COUNT 1)
if(NOT DBZ_VERSION MATCHES "^([0-9]+)\\.([0-9]+)\\.([0-9]+)$")
    message(FATAL_ERROR "VERSION must be MAJOR.MINOR.PATCH, got '${DBZ_VERSION}'")
endif()
set(DBZ_VERSION_COMMAS "${CMAKE_MATCH_1},${CMAKE_MATCH_2},${CMAKE_MATCH_3},0")
# Icon: the private cover-art icon when present (see ../CMakeLists.txt), else generic.
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../assets/boxart/psxrecomp.ico")
    set(DBZ_ICON_FILE "${CMAKE_CURRENT_SOURCE_DIR}/../assets/boxart/psxrecomp.ico")
else()
    set(DBZ_ICON_FILE "${CMAKE_CURRENT_SOURCE_DIR}/../assets/psxrecomp.ico")
endif()
file(TO_CMAKE_PATH "${DBZ_ICON_FILE}" DBZ_ICON_FILE)
configure_file(dbz_version.h.in "${CMAKE_CURRENT_BINARY_DIR}/dbz_version.h" @ONLY)

add_executable(DeadBallZone WIN32 dbz_launcher.c dbz_launcher.rc)
target_include_directories(DeadBallZone PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
set_property(TARGET DeadBallZone PROPERTY C_STANDARD 99)
target_compile_definitions(DeadBallZone PRIVATE UNICODE _UNICODE _WIN32_WINNT=0x0A00 WINVER=0x0A00)
target_compile_options(DeadBallZone PRIVATE -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers)
# wWinMain entry; no compiler runtime DLLs beside the exe; no link time in the PE
# header, so the same sources and toolchain give the same bytes (release ZIP).
target_link_options(DeadBallZone PRIVATE -municode -static -Wl,--no-insert-timestamp)
target_link_libraries(DeadBallZone PRIVATE comctl32 comdlg32 bcrypt shell32 ole32 advapi32)
