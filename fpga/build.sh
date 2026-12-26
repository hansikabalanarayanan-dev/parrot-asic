#!/bin/sh
# Rebuild parrot.fs. Needs: pip install yowasp-yosys yowasp-nextpnr-himbaechel-gowin apycula
set -e
cd "$(dirname "$0")"
yowasp-yosys -q -p "read_verilog parrot_fpga.v ../src/project.v ../src/engine.v ../src/listener.v; synth_gowin -top parrot_fpga -json synth.json"
yowasp-nextpnr-himbaechel-gowin --device GW2AR-LV18QN88C8/I7 --json synth.json --write routed.json --freq 27 --vopt family=GW2A-18C --vopt cst=tangnano20k.cst
gowin_pack -d GW2A-18C -o parrot.fs routed.json
