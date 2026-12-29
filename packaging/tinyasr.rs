//! Private TinyASR worker. Input is DictaDock's signed 16 kHz mono PCM.
#![forbid(unsafe_code)]
use std::{env, fs::File, io::Read, path::PathBuf, process::ExitCode};
use tinyasr::{DEFAULT_BEAM, Models, Transcription};

fn run() -> Result<(), String> {
    let mut args = env::args_os().skip(1);
    let mut path = || args.next().map(PathBuf::from).ok_or("Missing file path");
    let model = path()?;
    let vad = path()?;
    let mut models = Models::load_file(model, vad)
        .map_err(|why| format!("TinyASR could not read the speech pack or voice detector ({why}). Check the download and model version."))?;
    models.set_threads(4);
    let languages = models.langs();
    let lang = languages.first().ok_or("TinyASR pack has no languages.")?;
    let (mut audio, language) = match args.next() {
        Some(file) => (
            Some(File::open(file).map_err(|e| format!("Cannot read recording: {e}"))?),
            args.next()
                .ok_or("Choose a language.")?
                .into_string()
                .map_err(|_| "Invalid language")?,
        ),
        None => (None, lang.to_string()),
    };
    let mut decoder = Transcription::new(&models, &language, DEFAULT_BEAM)?;
    let mut text = String::new();
    let mut buffer = [0u8; 32000];
    loop {
        let mut count = 0;
        if let Some(file) = &mut audio {
            while count < buffer.len() {
                let n = file
                    .read(&mut buffer[count..])
                    .map_err(|e| format!("Audio read failed: {e}"))?;
                if n == 0 {
                    break;
                }
                count += n;
            }
        } else {
            count = buffer.len(); // Test a second of silence before accepting an import.
        }
        let pcm: Vec<f32> = buffer[..count]
            .chunks_exact(2)
            .map(|s| i16::from_le_bytes([s[0], s[1]]) as f32 / 32768.0)
            .collect();
        decoder.push(&pcm);
        let last = count < buffer.len() || audio.is_none();
        if last {
            decoder.finish();
        }
        for words in &mut decoder {
            for word in words {
                if !word.join && !text.is_empty() {
                    text.push(' ');
                }
                text.push_str(&word.text);
            }
        }
        if last {
            break;
        }
    }
    if audio.is_none() {
        println!("{}", languages.join(" "));
    } else {
        print!("{text}");
    }
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}
