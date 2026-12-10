# Your own music

During play the AI picks a mood for each moment of the story, and the chat plays music for it.
Out of the box the music is generated live in the browser. To use your own tracks instead, put audio files
(`.mp3`, `.ogg`, `.opus`, `.wav`, `.m4a`, `.flac`) into a folder named after the mood:

```
music/
  calm/        romantic/    cheerful/
  tense/       action/      sad/
  mysterious/  eerie/       epic/
```

A mood with at least one file plays those files in a shuffled loop; other moods keep the generated music.
Files here are git-ignored. Check the license of anything you add.
