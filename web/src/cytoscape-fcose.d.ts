// cytoscape-fcose ships no type declarations of its own and none exist on
// DefinitelyTyped; its export is the extension function cytoscape.use expects,
// which is all this build does with it.
declare module "cytoscape-fcose" {
  import type cytoscape from "cytoscape";
  const fcose: cytoscape.Ext;
  export default fcose;
}
