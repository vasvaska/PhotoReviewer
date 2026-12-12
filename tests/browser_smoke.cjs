// Compatibility entrypoint; the new test creates its own isolated app and generated media.
process.argv.length = 2;
require("./browser_workflow.cjs");
