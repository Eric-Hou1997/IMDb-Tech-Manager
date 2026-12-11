use crate::{AppError, Result};
use std::io::{self, Read};
use std::path::{Component, Path, PathBuf};

/// Read only a bounded regular file. Check the opened handle as the entry can
/// change after its caller authorized the path (for example on a shared NAS).
pub(crate) fn read_limited(path: &Path, limit: u64) -> io::Result<Vec<u8>> {
    fn validate(meta: &std::fs::Metadata, limit: u64) -> io::Result<()> {
        if !meta.is_file() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Expected a regular file",
            ));
        }
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            if meta.file_attributes() & 0x400 != 0 {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "Unexpected reparse point",
                ));
            }
        }
        if meta.len() > limit {
            return Err(io::ErrorKind::FileTooLarge.into());
        }
        Ok(())
    }
    validate(&std::fs::symlink_metadata(path)?, limit)?;
    let mut options = std::fs::OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(0x0020_0000); // FILE_FLAG_OPEN_REPARSE_POINT
    }
    let file = options.open(path)?;
    validate(&file.metadata()?, limit)?;
    let mut bytes = Vec::new();
    file.take(limit + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > limit {
        return Err(io::ErrorKind::FileTooLarge.into());
    }
    Ok(bytes)
}

// Platform path policy lives here; callers never authorize a path using a string prefix.
pub fn checked(path: &Path) -> Result<PathBuf> {
    checked_path(path, false)
}
/// Retain an already configured offline library without granting file access.
/// Existing ancestors still must pass the same symlink/reparse policy; every
/// actual NFO operation continues to use `checked`/`within`.
pub fn checked_or_missing(path: &Path) -> Result<PathBuf> {
    checked_path(path, true)
}
fn checked_path(path: &Path, allow_missing: bool) -> Result<PathBuf> {
    if !path.is_absolute() {
        return Err(AppError::new("invalid-path", "Absolute path required").at(path.display()));
    }
    let mut walked = PathBuf::new();
    let mut missing = false;
    for part in path.components() {
        if matches!(part, Component::ParentDir) {
            return Err(
                AppError::new("ambiguous-path", "Parent traversal rejected").at(path.display())
            );
        }
        walked.push(part);
        // A Windows drive/UNC prefix is not a filesystem object until RootDir.
        if matches!(part, Component::Prefix(_)) {
            continue;
        }
        let meta = match std::fs::symlink_metadata(&walked) {
            Err(e) if allow_missing && e.kind() == std::io::ErrorKind::NotFound => {
                missing = true;
                continue;
            }
            result => {
                result.map_err(|e| AppError::new("path-unavailable", e).at(walked.display()))?
            }
        };
        if meta.file_type().is_symlink() {
            return Err(AppError::new(
                "ambiguous-path",
                "Symbolic links require an explicit real root",
            )
            .at(walked.display()));
        }
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            if meta.file_attributes() & 0x400 != 0 {
                return Err(
                    AppError::new("ambiguous-path", "Reparse point rejected").at(walked.display())
                );
            }
        }
    }
    if missing {
        return Ok(walked);
    }
    path.canonicalize()
        .map_err(|e| AppError::new("path-unavailable", e).at(path.display()))
}
pub fn within(root: &Path, path: &Path) -> Result<PathBuf> {
    let root = checked(root)?;
    let path = checked(path)?;
    if !path.starts_with(root) {
        return Err(
            AppError::new("outside-root", "Path is outside configured root").at(path.display()),
        );
    }
    Ok(path)
}
