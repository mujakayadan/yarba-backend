#let data = json(bytes(sys.inputs.document))
#let style = data.style
#let centered = ("classic", "standard", "academic").contains(style)
#let sans = ("modern", "minimal").contains(style)
#let font = if sans { ("DejaVu Sans", "Arial", "Liberation Sans") } else if style == "classic" { "New Computer Modern" } else { "Libertinus Serif" }
#let ink = (modern: "#163653", academic: "#75223a", editorial: "#422f29",
  minimal: "#293238").at(style, default: "#171717")
#let accent = rgb((modern: "#00735c", editorial: "#a24c32",
  minimal: "#53646a").at(style, default: ink))

#let contact-icon(kind) = {
  let paths = (
    phone: "M8 2h8q2 0 2 2v16q0 2-2 2H8q-2 0-2-2V4q0-2 2-2ZM10 18h4",
    email: "M2 5h20v14H2ZM2 6l10 8 10-8",
    linkedin: "M3 3h18v18H3ZM7 10v7M7 7v.2M11 10v7M11 13a3 3 0 0 1 6 0v4",
    github: "M7 6l-6 6 6 6M17 6l6 6-6 6M14 3l-4 18",
    website: "M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0M2 12h20M12 2Q3 12 12 22Q21 12 12 2",
    address: "M12 22Q4 14 4 10a8 8 0 1 1 16 0Q20 14 12 22ZM9 10a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
  )
  let svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><path fill='none' stroke='" + ink + "' stroke-width='2' stroke-linecap='round' stroke-linejoin='round' d='" + paths.at(kind) + "'/></svg>"
  box(baseline: 1pt, image(bytes(svg), format: "svg", width: 9pt, alt: none))
}

#let masthead(header) = align(if centered { center } else { left })[
  #set par(spacing: 8pt)
  #text(size: if sans { 22pt } else { 25pt }, fill: rgb(ink),
    weight: if style == "minimal" { "regular" } else { "bold" }, header.name)

  #if header.contacts.len() > 0 { text(size: if data.kind == "resume" { 10pt } else { 9pt }, fill: accent, header.contacts.map(item => {
    let label = box[#contact-icon(item.kind)#h(2pt)#item.label]
    if item.url == "" { label } else { link(item.url, label) }
  }).join([#h(7pt) ])) }
]

#let resume-size = if sans { 10pt } else { 11pt }
#let resume-width = 612pt - 80pt
#let skill-row(label, tags) = text(size: resume-size)[#strong(label.trim(":")): #tags]
