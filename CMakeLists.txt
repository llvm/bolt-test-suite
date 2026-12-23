# BOLT large test suite

# These tests run BOLT using large binaries built from open-source projects.

find_package(Python3 COMPONENTS Interpreter)

set(BOLT_TEST_SUITE_SOURCE_DIR ${CMAKE_CURRENT_SOURCE_DIR})
set(BOLT_TEST_SUITE_BINARY_DIR ${CMAKE_CURRENT_BINARY_DIR})

set(BOLT_TEST_SUITE_DEPS
  FileCheck
  llvm-bolt
  )

if (NOT DEFINED Python3_EXECUTABLE)
  message(FATAL_ERROR "Cannot run bolt-test-suite without python 3")
endif()

configure_lit_site_cfg(
  ${CMAKE_CURRENT_SOURCE_DIR}/lit.site.cfg.py.in
  ${CMAKE_CURRENT_BINARY_DIR}/lit.site.cfg.py
  MAIN_CONFIG
  ${CMAKE_CURRENT_SOURCE_DIR}/lit.cfg.py
  )

# This may easily OOM the machine, so we limit jobs to 4
add_lit_testsuite(check-bolt-test-suite "Running BOLT large binary test suite"
  ${CMAKE_CURRENT_BINARY_DIR}
  DEPENDS ${BOLT_TEST_SUITE_DEPS}
  ARGS "-j4"
  )

add_lit_testsuites(BOLT_TEST_SUITE ${CMAKE_CURRENT_SOURCE_DIR}
  DEPENDS ${BOLT_TEST_SUITE_DEPS}
  )

set_target_properties(check-bolt-test-suite PROPERTIES
  FOLDER "BOLT large binary test suite"
  )
