"""Compiled from Soul by soul.py compile.

Requires the Soul runtime (soul.py) on the Python path.
Capabilities, tools, tracing, budgets, and timeouts are
enforced by the runtime exactly as in the interpreter.
"""

from soul import (DefaultThunk, Env, NO_DEFAULT,
                  ReturnSignal, SoulError, SoulRuntime, truthy)


def run(runtime=None, **host):
    rt = runtime if runtime is not None else SoulRuntime(**host)
    env = Env()
    try:
        rt.tick(2)
        rt.declare_goal('Greet Greg and prove the basics work')
        rt.tick(3)
        rt.set_budget(1000)
        rt.tick(5)
        def _soul_fn_1(env):
            rt.tick(6)
            raise ReturnSignal(rt.binary_op('+', 'Hello, ', env.get('name', 6), 6))
        env.vars['greet'] = rt.make_function('greet', ['name'], _soul_fn_1, env)
        rt.tick(9)
        env.vars['message'] = rt.call_function(env.get('greet', 9), 'greet', ['Greg'], {}, 9)
        rt.tick(10)
        rt.say_value(env.get('message', 10))
        rt.tick(12)
        for _ in range(rt.repeat_count(3, 12)):
            rt.tick(12)
            env_2 = Env(env)
            rt.tick(13)
            rt.say_value('Soul is awake.')
        rt.tick(16)
        rt.ensure_value(rt.binary_op('==', env.get('message', 16), 'Hello, Greg', 16), 'the greeting came out wrong', 16)
    except ReturnSignal:
        pass
    return rt


def main(**host):
    return run(**host)


if __name__ == "__main__":
    main()
