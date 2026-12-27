# How to use these prompts

| File | Person | Branch | Part |
|---|---|---|---|
| [YISHENG.md](YISHENG.md) | Yisheng | `yisheng/rtl` | the chip: Verilog in `src/` |
| [KAAN.md](KAAN.md) | Kaan | `kaan/software` | assembler, model, protocol programs, host driver, README |
| [ZIHONG.md](ZIHONG.md) | Zihong | `zihong/verification` | tests, proofs, SRAM, layout, reports |

**Set up once**
```
git clone https://github.com/halolb39102/Jane-Street-Big-Boys.git && cd Jane-Street-Big-Boys
git checkout -b yisheng/rtl        # or kaan/software, or zihong/verification
python3 -m pip install pytest cocotb==2.1.0
```
You also want Verilator, Yosys and Icarus Verilog 13. The [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) has all of them plus SymbiYosys and the solvers.

**Each prompt**
1. Open a new chat in the repo folder, on your branch. One prompt per chat keeps the context clean.
2. Paste the *Opening* from the top of your file, then the prompt.
3. Do the prompts in order. Read the proof it shows you before you accept it.
4. Commit. Push your branch every evening.

**Why the parts do not collide.** Each person edits different folders, and `docs/interfaces.md` fixes everything that crosses a border. Nobody has to wait: Kaan and Zihong work against the model until the RTL arrives, and Yisheng has his own small test benches.

**Merge three times, not once:** Jan 2, Jan 6 and Jan 12. Order: Yisheng, Kaan, Zihong. Each merge is a pull request that another person reads.
```
git fetch && git merge origin/main     # on your branch, fix anything here first
git push -u origin HEAD                # then open the pull request on GitHub
```
