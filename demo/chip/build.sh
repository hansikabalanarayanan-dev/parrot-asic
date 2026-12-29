#!/bin/sh
# src/*.v -> demo/chip/chip.wasm. Needs: pip install yowasp-yosys ziglang
set -e; cd "$(dirname "$0")"; T=$(mktemp -d)
yowasp-yosys -q -p "read_verilog ../../src/project.v ../../src/engine.v ../../src/listener.v; hierarchy -top tt_um_parrot; proc; flatten; opt; clean; write_cxxrtl -O6 -g0 chip.cc"
mv chip.cc "$T"; cp wrap.cc "$T"
I=$(python3 -c "import yowasp_yosys, os; print(os.path.dirname(yowasp_yosys.__file__))")/share/include/backends/cxxrtl/runtime
python3 -m ziglang c++ -target wasm32-wasi -mexec-model=reactor -O3 -s -w -fno-exceptions -std=c++17 -DNDEBUG -I"$I" "$T/wrap.cc" -o chip.wasm -Wl,--export-dynamic
rm -r "$T"; ls -l chip.wasm
