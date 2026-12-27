import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { apiBaseProblem } from "./src/apiBaseCheck";

export default defineConfig(({ command, mode }) => {
  // The address is copied into the bundle, so a wrong one cannot be corrected later.
  // Stop the build instead of publishing a site that cannot work. `npm run dev` is not checked.
  if (command === "build") {
    // Reads frontend/.env; a real environment variable (as on Render) wins over the file.
    const problem = apiBaseProblem(loadEnv(mode, ".", "VITE_").VITE_API_BASE);
    if (problem) {
      throw new Error(`${problem} Set it to the public https:// address of the API, then build again.`);
    }
  }
  return {
    plugins: [react(), tailwindcss()],
    server: { port: 5173 },
  };
});
