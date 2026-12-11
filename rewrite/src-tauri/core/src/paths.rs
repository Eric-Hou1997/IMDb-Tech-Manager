use crate::{AppError, Result};
use std::io::{self, Read};
use std::path::{Component, Path, PathBuf};

/// Flush a file or directory involved in an NFO replacement. On macOS
/// sync_all requests F_FULLFSYNC, which some mounted volumes do not implement.
pub(crate) fn sync_file(file: &std::fs::File) -> io::Result<()> {
    let result = file.sync_all();
    #[cfg(target_os = "macos")]
    let result = sync_macos(file, result);
    result
}

#[cfg(target_os = "macos")]
fn sync_macos(file: &std::fs::File, full_sync: io::Result<()>) -> io::Result<()> {
    use std::os::fd::AsRawFd;
    match full_sync {
        Err(error) if matches!(error.raw_os_error(), Some(libc::ENOTSUP | libc::EOPNOTSUPP)) => {}
        result => return result,
    }
    loop {
        // SAFETY: the borrowed file keeps the descriptor open for this call.
        if unsafe { libc::fsync(file.as_raw_fd()) } == 0 {
            return Ok(());
        }
        let error = io::Error::last_os_error();
        if error.kind() != io::ErrorKind::Interrupted {
            return Err(error);
        }
    }
}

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

#[cfg(all(test, target_os = "macos"))]
mod sync_tests {
    use super::sync_macos;
    use std::{
        fs::File,
        io,
        os::fd::{AsRawFd, OwnedFd},
        os::unix::net::UnixStream,
    };

    #[test]
    fn unsupported_full_sync_uses_standard_sync_and_propagates_errors() {
        let file = tempfile::tempfile().unwrap();
        let dir = tempfile::tempdir().unwrap();
        for fd in [file, File::open(dir.path()).unwrap()] {
            for code in [libc::ENOTSUP, libc::EOPNOTSUPP] {
                sync_macos(&fd, Err(io::Error::from_raw_os_error(code))).unwrap();
            }
            for code in [libc::EIO, libc::ENOSPC, libc::EACCES] {
                let error = sync_macos(&fd, Err(io::Error::from_raw_os_error(code))).unwrap_err();
                assert_eq!(error.raw_os_error(), Some(code));
            }
        }
        // A socket cannot be fsynced. The fallback must return its real error.
        let (socket, _peer) = UnixStream::pair().unwrap();
        let fd = File::from(OwnedFd::from(socket));
        // Darwin releases differ on which errno a socket returns from fsync.
        // SAFETY: fd is still owned here.
        assert_eq!(unsafe { libc::fsync(fd.as_raw_fd()) }, -1);
        let expected = io::Error::last_os_error();
        let error = sync_macos(&fd, Err(io::Error::from_raw_os_error(libc::ENOTSUP))).unwrap_err();
        assert_eq!(error.raw_os_error(), expected.raw_os_error());
    }
}
