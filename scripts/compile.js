// 컨트랙트를 컴파일해 contracts/build/*.json 으로 저장한다.
// 빌드 산출물은 저장소에 포함되므로, 실행만 하는 사람은 이 스크립트를 돌릴 필요가 없다.
//   준비: (cd tools/solcjs && npm install)   실행: node scripts/compile.js
const fs = require("fs");
const path = require("path");
const solc = require("../tools/solcjs/node_modules/solc");

const root = path.resolve(__dirname, "..");
const srcDir = path.join(root, "contracts");
const outDir = path.join(srcDir, "build");

const sources = {};
for (const f of fs.readdirSync(srcDir).filter((f) => f.endsWith(".sol")).sort()) {
  sources[f] = { content: fs.readFileSync(path.join(srcDir, f), "utf8") };
}

const input = {
  language: "Solidity",
  sources,
  settings: {
    optimizer: { enabled: true, runs: 200 },
    evmVersion: "paris",
    outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } },
  },
};

const output = JSON.parse(
  solc.compile(JSON.stringify(input), {
    import: (p) => ({ contents: fs.readFileSync(path.join(srcDir, path.basename(p)), "utf8") }),
  })
);

const errors = (output.errors || []).filter((e) => e.severity === "error");
for (const e of output.errors || []) console.error(e.formattedMessage);
if (errors.length) process.exit(1);

fs.mkdirSync(outDir, { recursive: true });
for (const [file, contracts] of Object.entries(output.contracts)) {
  if (path.basename(file) !== file) continue;
  for (const [name, c] of Object.entries(contracts)) {
    if (!sources[`${name}.sol`]) continue;
    const out = path.join(outDir, `${name}.json`);
    fs.writeFileSync(out, JSON.stringify({ abi: c.abi, bytecode: "0x" + c.evm.bytecode.object, compiler: `solc ${solc.version()}` }, null, 1));
    console.log(`${name}: ${c.evm.bytecode.object.length / 2} bytes → ${path.relative(root, out)}`);
  }
}
