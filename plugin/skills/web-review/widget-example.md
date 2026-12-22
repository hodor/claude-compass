# Adding a widget: the full example

The rules of the web-review skill's section "Adding a widget", then a whole counter widget.

- Declare the type `{ name, fields }`, a unique short `name` and the saved fields.
- Write the factory `(host) => widget`; `host` is `{ doc, save(record) }`.
- The widget has `draw(parent)`, `state()`, `save()` giving `{ type, ...state() }` and `restore(record)`; it calls `host.save(widget.save())` after each change, its one way to save.
- Register each type once; a factory with no type or a taken type is refused. A saved record of an unregistered type stays in the file, drawn as a `data-widget-missing` marker.
- Built-ins: `plugin/obsidian/compass-review/widgets/index.js`.

## The counter widget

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

