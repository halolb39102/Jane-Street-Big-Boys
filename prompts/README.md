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

## Merges

We merge after certain prompts, not on dates. Your file shows a line like `MERGE 2` in its prompt table. When you reach it, stop, push, and tell the others.

| Merge | Yisheng has done | Kaan has done | Zihong has done |
|---|---|---|---|
| 1, the spec | Y1 | K1 | Z1 |
| 2, the parts | Y4 | K3 | Z3 |
| 3, the first chip, then tag `isa-freeze` | Y9 | K6 | Z4 |
| 4, the final chip | Y11 job 1 | K9 | Z10 |
| 5, the write-up | | K11 | Z12 |

Details and the reasons are in [docs/interfaces.md](../docs/interfaces.md), section "Merges". While you wait, go on with your next prompt unless that table says it is blocked.

**Merge prompt.** Order: Yisheng, Kaan, Zihong. Each person pastes this into a new chat on their own branch:

```
Read CLAUDE.md and the section "Merges" in docs/interfaces.md. We are doing merge number N. I am <name>.

1. Check that every prompt of mine up to this merge meets its "Done when" line. Run the checks again and show the
   output. If one is not met, stop and tell me.
2. git fetch, then merge origin/main into my branch. If there is a conflict in a file that is not mine, take the
   version from main and tell me. If it is in a file of mine, explain both sides before you solve it.
3. Run python3 -m pytest tools -q, the lint, and cd test && make. Show the output.
4. If something fails only after merging, find out whose part is at fault by quoting docs/isa.md or
   docs/interfaces.md. Fix it only if the file is mine. Otherwise write a bug report for its owner.
5. When all is green, show me the list of changed files and wait for my OK. Then push my branch and open a pull
   request named "Merge N: <name>", with what works now and what does not.
```

The last person of each merge checks the "must work" column in `docs/interfaces.md` on `main`. After merge 3 that person also sets the tag:
```
git checkout main && git pull && git tag isa-freeze && git push origin isa-freeze
```
