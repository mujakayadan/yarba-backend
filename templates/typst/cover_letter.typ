#import "theme.typ": data, font, sans, accent, masthead
#set page(paper: "us-letter", margin: (x: 1in, y: 0.85in))
#set text(font: font, size: if sans { 10.5pt } else { 12pt }, fill: rgb("#202529"))
#set par(leading: 5pt, spacing: 12pt)

#masthead(data.header)
#block(width: 100%, height: 1pt, fill: accent)
#align(right, datetime.today().display("[month repr:long] [day], [year]"))
#block(sticky: true)[
  #strong(data.company)
  #if data.job != "" { linebreak(); data.job }
]
#for line in data.body {
  if line.trim() != "" { block(line) }
}
#block(breakable: false)[
  #data.closing

  #strong(data.header.name)
]
