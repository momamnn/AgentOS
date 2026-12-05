/** 生成节点。文本一律走文本节点，不把接口内容写进 HTML。 */

export function textOrEmpty(value) {
  return value === null || value === undefined || value === "" ? "尚未产生" : String(value);
}

export function h(tag, props, ...children) {
  const node = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value == null || value === false) continue;
      if (key === "class") {
        node.className = String(value);
      } else if (key === "dataset" && typeof value === "object") {
        for (const [name, item] of Object.entries(value)) {
          node.dataset[name] = String(item);
        }
      } else if (key === "value" && (tag === "input" || tag === "textarea")) {
        node.value = String(value);
      } else if (key.startsWith("on") && typeof value === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (value === true) {
        node.setAttribute(key, "");
      } else {
        node.setAttribute(key, String(value));
      }
    }
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function pairs(className, items) {
  return h(
    "dl",
    { class: className },
    ...items.map(([name, value]) => h("div", null, h("dt", null, name), h("dd", null, value))),
  );
}

export function stageTrack(steps) {
  return h(
    "div",
    { class: "stages", style: `--count:${steps.length}` },
    ...steps.map((step) => h(
      "div",
      { class: `stage ${step.state}` },
      h("div", { class: "dot" }),
      h("div", { class: "name" }, step.name),
      h("div", { class: "state" }, step.label),
    )),
  );
}
