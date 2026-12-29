#let data = json(bytes(sys.inputs.document))
#let style = data.style
#let centered = ("classic", "standard", "academic").contains(style)
#let sans = ("modern", "minimal").contains(style)
#let font = if sans { ("DejaVu Sans", "Arial", "Liberation Sans") } else if style == "classic" { "New Computer Modern" } else { "Libertinus Serif" }
#let ink = (modern: "#163653", academic: "#75223a", editorial: "#422f29",
  minimal: "#293238").at(style, default: "#171717")
#let accent = rgb((modern: "#00735c", editorial: "#a24c32",
  minimal: "#53646a").at(style, default: ink))

#let masthead(header) = align(if centered { center } else { left })[
  #set par(spacing: 5pt)
  #text(size: if sans { 22pt } else { 25pt }, fill: rgb(ink),
    weight: if style == "minimal" { "regular" } else { "bold" }, header.name)

  #if header.contacts.len() > 0 { text(size: 9pt, fill: accent, header.contacts.map(item => {
    if item.url == "" { item.label } else { link(item.url, item.label) }
  }).join([ #h(1pt)·#h(1pt) ])) }
]
