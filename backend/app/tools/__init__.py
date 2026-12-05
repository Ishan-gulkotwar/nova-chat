"""Tools the model can call while answering: calculator, clock, web page reader, web search.

The model never runs code itself. It asks for a tool by name with JSON arguments,
our server validates the arguments and runs the tool, and the result goes back
into the conversation. See loop.py for the bounded request -> run -> continue cycle.
"""
