import { memo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeHighlight from "rehype-highlight";
import { Check, Copy } from "lucide-react";

function textOf(node: any): string {
  if (typeof node === "string") return node;
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (node?.props?.children) return textOf(node.props.children);
  return "";
}

function CodeBlock({ children, className }: any) {
  const [copied, setCopied] = useState(false);
  const lang = /language-([\w+#-]+)/.exec(className || "")?.[1] || "";
  const raw = textOf(children).replace(/\n$/, "");
  return (
    <div className="codeblock">
      <div className="bar">
        <span>{lang || "код"}</span>
        <button className="icon-btn" style={{ width: 28, height: 28 }} title="Копировать"
          onClick={() => { navigator.clipboard.writeText(raw); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
          {copied ? <Check size={15} /> : <Copy size={15} />}
        </button>
      </div>
      <pre><code className={className}>{children}</code></pre>
    </div>
  );
}

export const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeHighlight, { detect: false, ignoreMissing: true }]]}
        components={{
          pre: ({ children }: any) => {
            const child = Array.isArray(children) ? children[0] : children;
            return <CodeBlock className={child?.props?.className}>{child?.props?.children}</CodeBlock>;
          },
          a: ({ href, children }: any) => <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>,
          img: ({ src, alt }: any) => <img src={src} alt={alt} style={{ maxWidth: "100%", borderRadius: 10 }} />,
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
});
