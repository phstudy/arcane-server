# cas_jit: the battle engine host (see src/main.cpp). Built by build.py, which also builds the guest C library this
# embeds (CAS_JIT_SHIM, an AArch64 ELF from guest/shim.c) and the synthetic engine the tests load (CAS_JIT_TEST_ENGINE).
cmake_minimum_required(VERSION 3.21)
project(cas_jit LANGUAGES C CXX)

set(CAS_JIT_SHIM "" CACHE FILEPATH "the guest C library (build.py guest builds it)")
if (NOT EXISTS "${CAS_JIT_SHIM}")
    message(FATAL_ERROR "CAS_JIT_SHIM must name the built guest C library (python native/cas_jit/build.py guest)")
endif()

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if (MSVC)
    # one self-contained executable: the C runtime linked in
    set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
endif()

# Dynarmic (third_party/VENDORED.txt): only the A64 frontend, no tests
set(DYNARMIC_FRONTENDS "A64" CACHE STRING "" FORCE)
set(DYNARMIC_TESTS OFF CACHE BOOL "" FORCE)
set(DYNARMIC_WARNINGS_AS_ERRORS OFF CACHE BOOL "" FORCE)
set(DYNARMIC_USE_PRECOMPILED_HEADERS OFF CACHE BOOL "" FORCE)
set(DYNARMIC_USE_BUNDLED_EXTERNALS ON CACHE BOOL "" FORCE)
add_subdirectory(third_party/dynarmic EXCLUDE_FROM_ALL)

# the shim, embedded as a byte array
file(READ "${CAS_JIT_SHIM}" shim_hex HEX)
string(REGEX REPLACE "([0-9a-f][0-9a-f])" "0x\\1," shim_bytes "${shim_hex}")
file(SIZE "${CAS_JIT_SHIM}" shim_size)
file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/shim_blob.cpp"
     "#include \"shim_blob.h\"\nconst unsigned char kShim[] = {${shim_bytes}};\nconst std::size_t kShimSize = ${shim_size};\n")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${CAS_JIT_SHIM}")

add_library(cas_jit_core STATIC src/guest_memory.cpp src/elf_loader.cpp src/machine.cpp src/protocol.cpp)
target_include_directories(cas_jit_core PUBLIC src)
target_link_libraries(cas_jit_core PRIVATE dynarmic)
if (WIN32)
    # <windows.h> without its min / max macros (they break std::min / std::max) and its rarely used parts
    target_compile_definitions(cas_jit_core PUBLIC NOMINMAX WIN32_LEAN_AND_MEAN)
endif()
if (NOT MSVC)
    target_compile_options(cas_jit_core PRIVATE -Wall -Wextra)
endif()

add_executable(cas_jit src/main.cpp "${CMAKE_CURRENT_BINARY_DIR}/shim_blob.cpp")
target_include_directories(cas_jit PRIVATE src)
target_link_libraries(cas_jit PRIVATE cas_jit_core)
if (CMAKE_SYSTEM_NAME STREQUAL "Linux")
    # runs on any glibc Linux of its architecture without a matching C++ runtime installed
    target_link_options(cas_jit PRIVATE -static-libstdc++ -static-libgcc)
endif()

# Unit tests: the loader and guest memory, the shim's functions run in the JIT, and the synthetic engine
# (guest/test_engine.c) run both natively and in the JIT, compared byte for byte.
add_executable(cas_jit_tests tests/unit_tests.cpp guest/test_engine.c)
target_include_directories(cas_jit_tests PRIVATE src)
target_compile_definitions(cas_jit_tests PRIVATE CAS_JIT_TEST_ENGINE_PREFIX=native_)
target_link_libraries(cas_jit_tests PRIVATE cas_jit_core)
