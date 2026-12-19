# Adding a widget: the full example

The web-review skill's section "Adding a widget" in short; this file holds the whole counter widget.

```js
const type = { name: "example-counter", fields: ["id", "count"] };

function factory(host) {
  let id = "";
  let count = 0;
  let label = null;
  const widget = {
    draw(parent) {
      const button = host.doc.createElement("button");
      label = host.doc.createTextNode(String(count));
      button.appendChild(label);
      button.addEventListener("click", () => {
        count += 1;
        label.nodeValue = String(count);
        host.save(widget.save());
      });
      parent.appendChild(button);
      return button;
    },
    state() { return { id, count }; },
    save() { return { type: type.name, id, count }; },
    restore(record) {
      id = record.id || "";
      count = record.count || 0;
      if (label) label.nodeValue = String(count);
    },
  };
  return widget;
}

const registry = CompassNotes.createWidgetRegistry();
registry.register(type, factory);
```

