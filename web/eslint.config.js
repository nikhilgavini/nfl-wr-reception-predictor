import js from "@eslint/js";
import hooks from "eslint-plugin-react-hooks";
import { defineConfig, globalIgnores } from "eslint/config";
import tseslint from "typescript-eslint";

export default defineConfig([
  globalIgnores(["dist", "src/schema.d.ts"]),
  js.configs.recommended,
  tseslint.configs.recommended,
  hooks.configs.flat.recommended,
]);
