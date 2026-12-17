import json, tiktoken
enc = tiktoken.get_encoding('cl100k_base')

# Same logical content: 3 findings from a research pass (id, title, confidence, evidence, summary)
records = [
  {"id":"F1","title":"Preloaded skill bodies dominate start context","confidence":"high","source":"session logs","summary":"Skills are the largest share of weighted tokens"},
  {"id":"F2","title":"Prompt cache breaks at first changed block","confidence":"high","source":"controlled launches","summary":"Only the system prefix is reused across sessions"},
  {"id":"F3","title":"Subagent reports uncapped","confidence":"medium","source":"gap review","summary":"No Compass cap on returned reports"},
]

def toks(s): return len(enc.encode(s))

json_pretty = json.dumps(records, indent=2)
json_compact = json.dumps(records, separators=(',',':'))
yaml_s = "\n".join(f"- id: {r['id']}\n  title: {r['title']}\n  confidence: {r['confidence']}\n  source: {r['source']}\n  summary: {r['summary']}" for r in records)
md_table = "| id | title | confidence | source | summary |\n|---|---|---|---|---|\n" + "\n".join(f"| {r['id']} | {r['title']} | {r['confidence']} | {r['source']} | {r['summary']} |" for r in records)
prose = "\n".join(f"{r['id']} ({r['confidence']}): {r['title']}. {r['summary']}. Evidence: {r['source']}." for r in records)
terse = "\n".join(f"{r['id']}|{r['confidence']}|{r['title']}|{r['summary']}|{r['source']}" for r in records)

# LLMLingua-style: drop low-info tokens (stopwords/fillers) from prose
import re
compressed = []
for r in records:
    s = f"{r['id']}: {r['title']}. {r['summary']}."
    s = re.sub(r'\b(the|a|an|of|are|is|at|on|to|from)\b','',s)
    s = re.sub(r'[ ]{2,}',' ',s)
    compressed.append(s)
compressed_s = "\n".join(compressed)

for name, s in [("JSON pretty", json_pretty), ("JSON compact", json_compact), ("YAML", yaml_s), ("Markdown table", md_table), ("Prose", prose), ("Terse pipe", terse), ("Compressed prose", compressed_s)]:
    print(f"{name:18} {toks(s):4} tokens  {len(s):4} chars  {len(s)/toks(s):5.2f} ch/tok")
