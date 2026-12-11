use crate::{hash, AppError, LibraryRoot, MediaItem, Ownership, Result, Tag};
use roxmltree::{Document, Node};
use std::{collections::BTreeMap, path::Path};
pub const MAX_NFO_BYTES: u64 = 32 * 1024 * 1024;
// Bump whenever parsing/ownership semantics change, including validation builds.
pub const PARSER_REVISION: u32 = 8;
fn text(node: Node<'_, '_>) -> String {
    node.descendants()
        .filter(|n| n.is_text())
        .filter_map(|n| n.text())
        .collect::<String>()
        .trim()
        .into()
}
fn direct(root: Node<'_, '_>, name: &str) -> String {
    root.children()
        .find(|n| n.has_tag_name(name))
        .map(text)
        .unwrap_or_default()
}
/// Older scrapers use imdbid, id, or a title URL. Other identifiers in a plot,
/// tag or linked episode do not identify the NFO itself.
pub(crate) fn imdb_identity(root: Node<'_, '_>, tech: Option<Node<'_, '_>>) -> Result<String> {
    static ID: std::sync::LazyLock<regex::Regex> =
        std::sync::LazyLock::new(|| regex::Regex::new(r"(?i)^tt[0-9]{5,12}$").unwrap());
    fn title_url(value: &str) -> Option<String> {
        let url = url::Url::parse(value).ok()?;
        if !matches!(url.scheme(), "https" | "http")
            || !matches!(
                url.host_str(),
                Some("imdb.com" | "www.imdb.com" | "m.imdb.com")
            )
        {
            return None;
        }
        let mut path = url.path_segments()?;
        match (path.next(), path.next()) {
            (Some("title"), Some(id)) if ID.is_match(id) => Some(id.to_ascii_lowercase()),
            _ => None,
        }
    }
    let mut ids = std::collections::BTreeSet::new();
    let mut links = std::collections::BTreeSet::new();
    for node in root.children() {
        let name = node.tag_name().name().to_ascii_lowercase();
        let is_id = matches!(name.as_str(), "imdbid" | "id")
            || name == "uniqueid"
                && node
                    .attribute("type")
                    .is_some_and(|t| t.eq_ignore_ascii_case("imdb"));
        if is_id || node.is_text() || matches!(name.as_str(), "url" | "imdburl") {
            let value = node.text().unwrap_or("").trim();
            if is_id && ID.is_match(value) {
                ids.insert(value.to_ascii_lowercase());
            } else if let Some(id) = title_url(value) {
                links.insert(id);
            }
        }
    }
    if let Some(id) = tech
        .and_then(|t| t.attribute("imdbid"))
        .map(str::trim)
        .filter(|id| !id.is_empty())
    {
        if !ID.is_match(id) {
            return Err(AppError::new(
                "imdb-title-mismatch",
                "Existing Technical Specs has an invalid IMDb title ID",
            ));
        }
        ids.insert(id.to_ascii_lowercase());
    }
    let effective = if ids.is_empty() { links } else { ids };
    if effective.len() > 1 {
        return Err(AppError::new(
            "imdb-title-mismatch",
            "NFO contains conflicting IMDb title IDs",
        ));
    }
    Ok(effective.into_iter().next().unwrap_or_default())
}

pub fn canonical_tag(value: &str) -> String {
    let text = value.split_whitespace().collect::<Vec<_>>().join(" ");
    let text = crate::ownership_key(&text);
    let colon = regex::Regex::new(r"\s*:\s*")
        .expect("constant regex")
        .replace_all(&text, ":")
        .into_owned();
    let ratio =
        regex::Regex::new(r"^(\d+(?:\.\d+)?):(\d+)(?:\s*\(.*\))?$").expect("constant regex");
    ratio
        .captures(&colon)
        .map(|c| format!("{}:{}", &c[1], &c[2]))
        .unwrap_or(colon)
}
pub fn parse(root: &LibraryRoot, path: &Path, raw: &[u8]) -> Result<MediaItem> {
    let source = std::str::from_utf8(raw)
        .map_err(|e| AppError::new("invalid-encoding", e).at(path.display()))?;
    let doc = Document::parse(source.trim_start_matches('\u{feff}'))
        .map_err(|e| AppError::new("invalid-xml", e).at(path.display()))?;
    let xml = doc.root_element();
    let kind = match xml.tag_name().name().to_ascii_lowercase().as_str() {
        "movie" => "Movie",
        "tvshow" => "Series",
        "season" => "Season",
        "episodedetails" => "Episode",
        _ => {
            return Err(
                AppError::new("unsupported-nfo", "Unsupported media element").at(path.display()),
            )
        }
    };
    let mut item = empty(root, path);
    item.source_hash = hash(raw);
    item.title = direct(xml, "title");
    item.series_key = direct(xml, "showtitle");
    item.year = direct(xml, "year");
    static DATE_ADDED: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    item.added_date = DATE_ADDED
        .get_or_init(|| regex::Regex::new(r"\d{4}-\d{2}-\d{2}").expect("constant date pattern"))
        .find(&direct(xml, "dateadded"))
        .map(|value| value.as_str().to_owned())
        .unwrap_or_default();
    item.kind = kind.into();
    item.season = direct(xml, "season");
    item.episode = direct(xml, "episode");
    if kind == "Episode" {
        let prefix = if !item.series_key.is_empty() {
            &item.series_key
        } else if !item.title.trim().is_empty() {
            item.title.trim()
        } else {
            "TV Episode"
        };
        let mut display = prefix.to_owned();
        if item.season.bytes().all(|b| b.is_ascii_digit())
            && item.episode.bytes().all(|b| b.is_ascii_digit())
            && !item.season.is_empty()
            && !item.episode.is_empty()
        {
            if let (Ok(season), Ok(episode)) =
                (item.season.parse::<u64>(), item.episode.parse::<u64>())
            {
                display.push_str(&format!(" S{season:02}E{episode:02}"));
            }
        }
        if !item.title.is_empty() && item.title != item.series_key {
            display.push(' ');
            display.push_str(&item.title);
        }
        item.title = display;
    }
    if item.title.is_empty() {
        item.title = path
            .file_stem()
            .unwrap_or_default()
            .to_string_lossy()
            .into_owned();
    }
    let tech = xml.children().rfind(|n| {
        n.has_tag_name("technicalspecs")
            && n.attribute("source")
                .is_some_and(|s| s.trim().eq_ignore_ascii_case("IMDb"))
    });
    match imdb_identity(xml, tech) {
        Ok(id) => item.imdb = id,
        Err(error) => item.error = Some(error.at(path.display())),
    }
    let mut owners = vec![];
    if let Some(tech) = tech {
        for section in tech.children().filter(|n| n.has_tag_name("section")) {
            let key = section.attribute("name").unwrap_or("").trim();
            if key.is_empty() {
                continue;
            }
            let mut values = vec![];
            for value in section
                .children()
                .filter(|n| n.has_tag_name("item"))
                .map(text)
            {
                if !value.is_empty() && !values.contains(&value) {
                    values.push(value);
                }
            }
            if !values.is_empty() {
                crate::collect_specs(&mut item.specs, key, values);
            }
        }
        let status = tech
            .attribute("status")
            .unwrap_or("ok")
            .trim()
            .to_ascii_lowercase();
        if !item.imdb.is_empty()
            && (!item.specs.is_empty() || ["empty", "no-tech"].contains(&status.as_str()))
        {
            item.spec_status = if tech
                .attribute("modified")
                .is_some_and(|v| v.trim().eq_ignore_ascii_case("manual"))
            {
                "manual"
            } else if matches!(status.as_str(), "empty" | "no-tech") {
                "empty"
            } else {
                "ready"
            }
            .into();
        }
        for (name, ownership) in [
            ("manualtags", Ownership::Manual),
            ("generatedtags", Ownership::Generated),
        ] {
            for manifest in tech.children().filter(|n| {
                n.has_tag_name(name)
                    && n.attribute("owner")
                        .is_some_and(|s| s.eq_ignore_ascii_case("IMDb Tech Manager"))
            }) {
                for tag in manifest.children().filter(|n| n.has_tag_name("tag")) {
                    owners.push((
                        canonical_tag(&text(tag)),
                        ownership.clone(),
                        manifest.attribute("engine").unwrap_or("").to_lowercase(),
                        tag.attribute("field").unwrap_or("").to_owned(),
                        false,
                    ));
                }
            }
        }
    }
    for value in xml
        .children()
        .filter(|n| n.has_tag_name("tag"))
        .map(text)
        .filter(|s| !s.is_empty())
    {
        let found = owners
            .iter_mut()
            .find(|o| !o.4 && o.0 == canonical_tag(&value));
        let (ownership, engine, field) = if let Some(o) = found {
            o.4 = true;
            (o.1.clone(), o.2.clone(), o.3.clone())
        } else {
            (Ownership::External, String::new(), String::new())
        };
        item.tags.push(Tag {
            value,
            ownership,
            engine,
            field,
        });
    }
    crate::inspector::derive(&mut item, tech, raw)?;
    Ok(item)
}
pub fn empty(root: &LibraryRoot, path: &Path) -> MediaItem {
    let path = path.to_string_lossy().into_owned();
    MediaItem {
        inspection: Default::default(),
        modified_at: 0,
        added_date: String::new(),
        spec_status: "missing".into(),
        parser_revision: PARSER_REVISION,
        id: hash(path.as_bytes()),
        root_id: root.id.clone(),
        space: root.space.clone(),
        path,
        source_hash: String::new(),
        title: String::new(),
        series_key: String::new(),
        year: String::new(),
        imdb: String::new(),
        kind: String::new(),
        season: String::new(),
        episode: String::new(),
        specs: BTreeMap::new(),
        tags: vec![],
        error: None,
    }
}
pub fn read(root: &LibraryRoot, path: &Path) -> Result<MediaItem> {
    let (real, raw) = read_bytes(root, path)?;
    let mut item = parse(root, &real, &raw)?;
    item.modified_at = std::fs::metadata(&real)
        .and_then(|m| m.modified())
        .map_err(|e| AppError::new("read-failed", e).at(path.display()))?
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    Ok(item)
}
pub fn read_bytes(root: &LibraryRoot, path: &Path) -> Result<(std::path::PathBuf, Vec<u8>)> {
    let real = crate::paths::within(Path::new(&root.path), path)?;
    let raw = read_nfo(&real)?;
    Ok((real, raw))
}

pub(crate) fn read_nfo(path: &Path) -> Result<Vec<u8>> {
    crate::paths::read_limited(path, MAX_NFO_BYTES).map_err(|error| {
        if error.kind() == std::io::ErrorKind::FileTooLarge {
            AppError::new("nfo-too-large", "NFO exceeds 32 MiB read limit")
        } else {
            AppError::new("read-failed", error)
        }
        .at(path.display())
    })
}
