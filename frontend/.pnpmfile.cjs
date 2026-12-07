module.exports = {
  hooks: {
    readPackage(pkg) {
      // The experimental tsgo backend still imports the classic TypeScript API.
      // Give those ESLint consumers their own TS 6 instead of the root TS 7 CLI.
      if (
        (pkg.name === "eslint-config-next" ||
          pkg.name === "typescript-eslint" ||
          pkg.name.startsWith("@typescript-eslint/") ||
          pkg.name === "ts-api-utils") &&
        pkg.peerDependencies?.typescript
      ) {
        pkg.dependencies = { ...pkg.dependencies, typescript: "6.0.3" };
        delete pkg.peerDependencies.typescript;
      }
      return pkg;
    },
  },
};
