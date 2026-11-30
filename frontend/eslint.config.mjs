import { dirname } from "path";
import { fileURLToPath } from "url";
import { FlatCompat } from "@eslint/eslintrc";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const compat = new FlatCompat({ baseDirectory: __dirname });

const eslintConfig = [
  ...compat.extends("next/core-web-vitals", "next/typescript"),
  {
    ignores: [".next/**", ".next-*/**", "node_modules/**", "next-env.d.ts", "lib/types.generated.ts"],
  },
  {
    rules: {
      // 生成物不参与 lint；契约类型由后端 schemagen 保证
      "@typescript-eslint/no-explicit-any": "error",
      // Q3 §4.1 / D51：ESM 长期约定，CJS 全局不存在，出现即报错，防止回退
      "no-restricted-globals": [
        "error",
        { "name": "require", "message": "项目按 ESM 写（Q3 D51），改用 import 或 await import()" },
        { "name": "module", "message": "项目按 ESM 写（Q3 D51），改用 export" },
        { "name": "__dirname", "message": "ESM 下请用 import.meta.dirname 或 fileURLToPath" },
        { "name": "__filename", "message": "ESM 下请用 import.meta.filename 或 fileURLToPath" },
      ],
    },
  },
];

export default eslintConfig;
