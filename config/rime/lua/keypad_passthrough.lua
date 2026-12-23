-- 小键盘数字不做选词：直接把已输入的编码和该数字一起上屏
local processor = {}

function processor.func(key, env)
    if key:release() then
        return 2
    end

    local code = key.keycode
    if code < 0xffb0 or code > 0xffb9 then
        return 2
    end

    local context = env.engine.context
    if not context:is_composing() then
        return 2
    end

    env.engine:commit_text(context.input .. tostring(code - 0xffb0))
    context:clear()
    return 1
end

return processor
