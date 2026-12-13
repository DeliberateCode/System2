cmake_minimum_required(VERSION 3.16)
project(cpp_cmake_app LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

add_library(math_lib src/math_lib.cpp)
target_include_directories(math_lib PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

enable_testing()
add_executable(test_math tests/test_math.cpp)
target_link_libraries(test_math PRIVATE math_lib)
add_test(NAME math_tests COMMAND test_math)
