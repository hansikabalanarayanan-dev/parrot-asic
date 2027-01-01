# Parrot tests

[cocotb](https://docs.cocotb.org/en/stable/) tests that drive the whole chip through its pins, as a real host would. The outside devices in `test.py` are written separately from the chip's programs.

```sh
pip install -r requirements.txt   # Icarus Verilog 12 is also needed (13 refuses one line of src/project.v)
make                              # all tests
make SEED=7                       # the same tests with other random data
```

To test the final gates, copy the netlist from the GitHub `gds` run to `gate_level_netlist.v` and run `make -B GATES=yes` with the PDK installed. GitHub does this on every push and takes a few hours.
