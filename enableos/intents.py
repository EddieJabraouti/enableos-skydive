"""Example phrasings per intent for the semantic layer. "the app" stands for whatever app was named.

To teach it something new, add a phrase to the right list: nothing is trained. `NONE` matters as much
as the rest: it is what ordinary talk, questions and big requests should land on.
"""
from .reflex import Call, call

APP = object()      # replaced by the app the user named

INTENTS: list[tuple[Call, list[str]]] = [
    (call("open", target=APP), [
        "open the app", "i want to use the app", "get the app going", "let me see the app", "can we play the app",
        "i feel like playing the app", "i need the app", "write something in the app", "take me to the app", "load the app", "boot up the app"]),
    (call("window", action="close", app=APP, guessed=True), [      # guessed: ask before closing
        "close the app", "quit the app", "exit the app", "get rid of the app", "kill the app", "i'm done with the app", "get out of the app", "the app can go away now",
        "shut down the app", "i don't need the app anymore", "end the app"]),
    (call("window", action="minimize", app=APP), [
        "minimize the app", "hide the app", "get the app out of my way", "put the app away", "tuck the app away"]),
    (call("window", action="maximize", app=APP), [
        "maximize the app", "make the app bigger", "make the app full screen", "blow up the app"]),
    (call("set_theme", mode="dark"), [
        "dark mode", "make everything dark", "my screen is too white", "the bright theme hurts my eyes",
        "use a darker theme", "switch the computer to dark colors", "these white windows are blinding", "this screen is burning my eyes", "switch to night colors"]),
    (call("set_theme", mode="light"), [
        "light mode", "make everything light", "use a brighter theme", "this dark theme is hard to read",
        "switch the computer to light colors"]),
    (call("set_volume", change=15), [
        "make it louder", "i can't hear it", "it's too quiet", "raise the volume", "boost the sound",
        "crank up the audio", "speak up the sound is low", "give me more volume", "turn that up a bit"]),
    (call("set_volume", change=-15), [
        "make it quieter", "it's too loud", "lower the volume", "bring the sound down", "that's deafening",
        "reduce the audio a bit", "that is too noisy", "turn that down a bit", "it's hurting my ears"]),
    (call("set_volume", mute=True), [
        "mute the sound", "silence the computer", "turn off the sound", "kill the audio", "no sound please",
        "make it silent", "cut the sound"]),
    (call("set_volume", mute=False), ["unmute", "turn the sound back on", "give me sound again", "bring back the audio"]),
    (call("media", action="play_pause"), [
        "pause the music", "stop the song", "hold the video", "resume the music", "start the music again",
        "keep playing the song"]),
    (call("media", action="next"), [
        "next song", "skip this track", "i don't like this song", "play something else", "go to the next track"]),
    (call("media", action="previous"), ["previous song", "play that last song again", "go back a track"]),
    (call("media", action="restart"), [
        "play this video from the beginning", "start the video over", "take the song back to the start", "i want to watch this from the start",
        "rewind it all the way"]),
    (call("window", action="show_desktop"), [
        "show the desktop", "hide all the windows", "clear my screen", "get everything out of the way"]),
    (call("screenshot"), ["take a screenshot", "capture my screen", "save a picture of the screen", "grab the screen"]),
    (call("lock"), ["lock the computer", "lock my screen", "i'm stepping away lock it", "secure the pc", "i'm leaving my desk lock everything"]),
    (call("open", target="downloads"), ["show my downloads", "where are the files i downloaded", "find my downloaded files", "bring up the file i just downloaded"]),
    (call("open", target="bluetooth settings"), [
        "bluetooth settings", "pair my headphones", "connect a bluetooth device", "connect my wireless headphones", "connect my earbuds"]),
    (call("open", target="wifi settings"), [
        "wifi settings", "connect to a different network", "change my internet connection", "join another wifi"]),
    (call("open", target="display settings"), [
        "display settings", "change my screen resolution", "set up my second monitor", "make the text on screen bigger", "everything on screen looks tiny"]),
    (call("open", target="update settings"), ["check for windows updates", "update my computer", "is windows up to date"]),
    (call("open", target="wallpaper settings"), ["change my wallpaper", "i want a new desktop background"]),
]

NONE = [
    "what time is it", "how are you doing today", "what is the capital of france", "tell me a joke",
    "write an email to my boss", "reply to the last message", "find a cheap flight", "book a table for dinner",
    "i'm going to the store later", "did you see the game last night", "yeah that sounds good to me",
    "i was talking to my friend about the app", "the app is really good", "what is the app",
    "how much does the app cost", "why is the app so slow", "install the app", "uninstall the app",
    "update the app", "search for something in the app", "send a message to someone in the app",
    "delete the file", "rename this folder", "move these files somewhere else", "summarize this page",
    "scroll to the comments", "fill in this form", "buy it now", "log in to my account", "turn off the computer",
    "restart the pc", "the music at the party was too loud", "she has a dark sense of humor", "the door is locked",
    "i heard a new song today", "it's getting dark outside", "turn off the lights", "close the door",
    "call my mom", "set a timer for ten minutes", "what's the weather", "okay", "hmm let me think", "thank you",
    "play a video about cooking", "change the settings in the app", "create a new document in the app",
]
