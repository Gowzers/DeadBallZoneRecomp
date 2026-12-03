# Copy the title's default keybinds.ini next to the exe if none is there yet.
# Never overwrites: the runtime and the player own the file once it exists.
# Usage: cmake -DSRC=<assets/keybinds.default.ini> -DDST=<exe dir>/keybinds.ini -P <this>
if(NOT DEFINED SRC OR NOT DEFINED DST)
    message(FATAL_ERROR "stage_default_keybinds.cmake: SRC and DST are required")
endif()
if(NOT EXISTS "${DST}")
    get_filename_component(_dst_dir "${DST}" DIRECTORY)
    file(MAKE_DIRECTORY "${_dst_dir}")
    file(COPY_FILE "${SRC}" "${DST}")
    message(STATUS "Staged default keybinds: ${DST}")
endif()
