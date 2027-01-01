#import "theme.typ": data, style, font, sans, ink, accent, masthead, resume-size, resume-width, skill-row
#let gap(normal, tight) = normal - (normal - tight) * data.compression
#let roomy = data.spacious
#let margin-y = gap(40pt, 32pt)
#set page(paper: "us-letter", margin: (x: 40pt, y: margin-y))
#set text(font: font, size: resume-size + (if roomy { 0.75pt } else { 0pt }), fill: rgb("#202529"))
#set par(leading: if roomy { 6pt } else { gap(5pt, 3pt) }, spacing: gap(5pt, 3pt))
#set block(spacing: gap(5pt, 3pt))
#set list(indent: 4pt, body-indent: 5pt, spacing: if roomy { 7pt } else { gap(5pt, 3pt) })

#let section-title(title) = block(width: 100%, sticky: true, breakable: false,
  above: gap(14pt, 8pt), below: gap(7pt, 5pt), inset: (bottom: 3pt),
  stroke: (bottom: (if style == "modern" { 1pt } else { 0.5pt }) + accent),
  text(size: 12pt, weight: "bold", fill: rgb(ink),
    if style == "classic" { smallcaps(title) } else { title }))

#let entry-row(label, detail) = grid(columns: (1fr, 28%), gutter: 7pt,
  label, align(right, text(size: 10pt, fill: accent, detail)))

#let entry(item, project, education) = {
  let title = strong(if item.url == "" { item.title } else { link(item.url, underline(item.title)) })
  let details = (item.subtitle, item.meta).filter(s => s != "")
  let extra = if details.len() > 0 { details.join(" · ") } else { "" }
  let courses = education and item.bullets.len() > 0
  let bullets = if courses { () } else { item.bullets }
  block(breakable: false, sticky: item.description != "" or bullets.len() > 0,
    above: 0pt, below: gap(5pt, 3pt), {
      set block(spacing: gap(4pt, 3pt))
      if project and extra != "" { title += [ · #emph(extra)] }
      entry-row(title, item.period)
      if (not project and extra != "") or item.location != "" {
        entry-row(if project { [] } else { emph(extra) }, item.location)
      }
      if courses { [Relevant Coursework: #item.bullets.join(", ")] }
    })
  if item.description != "" { block(item.description) }
  if bullets.len() > 0 {
    for (i, bullet) in bullets.enumerate() {
      block(breakable: bullet.len() > 700,
        sticky: i == 0 and bullets.len() > 1 or i == bullets.len() - 2,
        list(bullet))
    }
  }
}

#show regex("[\u{2013}\u{2014}]"): "-"
#masthead(data.header)
#show regex("(?i)\\b(https?://[a-z0-9][a-z0-9._:/?#=&%+~-]*[a-z0-9/]|(doi: *)?10\\.[0-9]{4,9}/[a-z0-9._;:/+()-]*[a-z0-9])"): it => {
  let web = lower(it.text).starts-with("http")
  let id = it.text.replace(regex("(?i)^doi: *"), "")
  let url = if web { id } else { "https://doi.org/" + id }
  let label = link(url, underline(it))
  if not web and it.text.len() <= 40 { box(label) } else { label }
}
#for section in data.sections {
  section-title(section.title)
  if section.layout == "summary" {
    block(section.text)
  } else if section.layout == "grouped_tags" {
    context {
      let pending = none
      let row(body) = block(above: gap(7pt, 4pt), body)
      for group in section.groups {
        let item = skill-row(group.label, group.tags_text)
        if pending == none {
          pending = item
        } else {
          let combined = [#pending #h(12pt)#item]
          if measure(combined).width <= resume-width * 0.97 {
            pending = combined
          } else {
            row(pending)
            pending = item
          }
        }
      }
      if pending != none { row(pending) }
    }
  } else {
    let education = section.layout == "timeline" and lower(section.title).contains(regex("education|coursework|academic"))
    for item in section.entries {
      let body = entry(item, section.layout == "bullets", education)
      context {
        let relax = data.relaxed_page != 0 and here().page() == data.relaxed_page
        set par(leading: if roomy { 7pt } else { 5.5pt }, spacing: 6pt) if relax
        set block(spacing: 6pt) if relax
        set list(spacing: if roomy { 8pt } else { 6pt }) if relax
        let height = measure(body, width: resume-width).height
        // An entry taller than a fresh US Letter page must flow across pages.
        block(breakable: height > 792pt - 2 * margin-y,
          above: if roomy { 16pt } else { gap(12pt, 8pt) }, body)
      }
    }
  }
}
