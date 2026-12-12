import { useEffect, useRef, useState } from "react";
import { EditorContent, useEditor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Image from "@tiptap/extension-image";
import TaskList from "@tiptap/extension-task-list";
import TaskItem from "@tiptap/extension-task-item";
import { uploadAsset } from "./api";
import { htmlToMarkdown, markdownToHtml } from "./markdown";

interface SlashCommand {
  label: string;
  hint: string;
  apply: (ed: NonNullable<ReturnType<typeof useEditor>>) => boolean;
}

const SLASH_COMMANDS: SlashCommand[] = [
  { label: "Heading 1", hint: "/h1", apply: (ed) => ed.chain().focus().setHeading({ level: 1 }).run() },
  { label: "Heading 2", hint: "/h2", apply: (ed) => ed.chain().focus().setHeading({ level: 2 }).run() },
  { label: "Checklist", hint: "/checklist", apply: (ed) => ed.chain().focus().toggleTaskList().run() },
  { label: "Bullet list", hint: "/list", apply: (ed) => ed.chain().focus().toggleBulletList().run() },
  { label: "Code block", hint: "/code", apply: (ed) => ed.chain().focus().toggleCodeBlock().run() },
  { label: "Callout (quote)", hint: "/callout", apply: (ed) => ed.chain().focus().toggleBlockquote().run() },
];

interface SlashState {
  from: number;
  query: string;
}

export function DocEditor({
  markdown,
  onSave,
}: {
  markdown: string;
  onSave: (markdown: string) => Promise<void>;
}) {
  const [slash, setSlash] = useState<SlashState | null>(null);
  const [status, setStatus] = useState("");
  const lastSaved = useRef(markdown);

  const editor = useEditor({
    extensions: [
      StarterKit,
      Image,
      TaskList,
      TaskItem.configure({ nested: true }),
    ],
    content: markdownToHtml(markdown),
    editorProps: {
      handlePaste: (_view, event) => {
        const items = Array.from(event.clipboardData?.items ?? []);
        const image = items.find((i) => i.type.startsWith("image/"));
        if (!image) return false;
        const file = image.getAsFile();
        if (!file) return false;
        event.preventDefault();
        void uploadAsset(file).then((res) => {
          editorRef.current
            ?.chain()
            .focus()
            .setImage({ src: res.url, alt: "pasted image" })
            .run();
        });
        return true;
      },
    },
    onUpdate: ({ editor: ed }) => {
      const { selection } = ed.state;
      const { $from } = selection;
      const before = $from.parent.textBetween(0, $from.parentOffset);
      const match = /\/(\w*)$/.exec(before);
      if (match && $from.parent.type.name === "paragraph") {
        setSlash({ from: $from.pos - match[0].length, query: match[1] });
      } else {
        setSlash(null);
      }
    },
  });
  const editorRef = useRef(editor);
  editorRef.current = editor;

  // External updates (SSE reload) replace content only when the editor
  // content differs from what we last saved - never clobber typing that
  // matches the incoming value, and stay quiet while focused.
  useEffect(() => {
    if (!editor) return;
    if (markdown === lastSaved.current) return;
    const currentMd = htmlToMarkdown(editor.getHTML());
    if (markdown !== currentMd && !editor.isFocused) {
      lastSaved.current = markdown;
      editor.commands.setContent(markdownToHtml(markdown));
    }
  }, [markdown, editor]);

  if (!editor) return null;

  const slashMatches = slash
    ? SLASH_COMMANDS.filter((c) => c.hint.toLowerCase().includes(slash.query.toLowerCase()) ||
        c.label.toLowerCase().includes(slash.query.toLowerCase()))
    : [];

  const runSlash = (cmd: SlashCommand) => {
    if (!slash) return;
    editor.chain().focus().deleteRange({ from: slash.from, to: editor.state.selection.from }).run();
    cmd.apply(editor);
    setSlash(null);
  };

  const save = async () => {
    const md = htmlToMarkdown(editor.getHTML());
    await onSave(md);
    lastSaved.current = md;
    setStatus("saved");
  };

  const tb = (label: string, run: () => boolean) => (
    <button type="button" key={label} onMouseDown={(e) => e.preventDefault()} onClick={() => run()}>
      {label}
    </button>
  );

  return (
    <div className="doc-editor">
      <div className="toolbar">
        {tb("H1", () => editor.chain().focus().setHeading({ level: 1 }).run())}
        {tb("H2", () => editor.chain().focus().setHeading({ level: 2 }).run())}
        {tb("B", () => editor.chain().focus().toggleBold().run())}
        {tb("List", () => editor.chain().focus().toggleBulletList().run())}
        {tb("Checklist", () => editor.chain().focus().toggleTaskList().run())}
        {tb("Code", () => editor.chain().focus().toggleCodeBlock().run())}
        {tb("Quote", () => editor.chain().focus().toggleBlockquote().run())}
        <span className="spacer" />
        <span className="hint">type / for commands · paste an image to attach it</span>
      </div>
      <div className="editor-wrap">
        <EditorContent editor={editor} />
        {slash && slashMatches.length > 0 && (
          <ul className="slash-menu">
            {slashMatches.map((cmd) => (
              <li key={cmd.label} onMouseDown={(e) => { e.preventDefault(); runSlash(cmd); }}>
                {cmd.label} <span className="hint">{cmd.hint}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <button type="button" onClick={() => void save()}>Save document</button>
      <span>{status}</span>
    </div>
  );
}
