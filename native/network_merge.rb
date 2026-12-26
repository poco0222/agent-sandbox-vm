# Prepare a profile-scoped listener without rewriting the subscription or global settings.
require 'yaml'
require 'date'
require 'json'
require 'digest'
require 'fileutils'

class ConfigError < StandardError; end

def require_config(condition, message)
  raise ConfigError, message unless condition
end

def mapping(value)
  return {} if value.nil?
  require_config(value.is_a?(Hash), 'Clash YAML 应为映射')
  value
end

def sequence(value)
  return [] if value.nil?
  require_config(value.is_a?(Array), 'Clash YAML 应为列表')
  value
end

# macOS Psych rejects YAML 1.2 flow URLs. Keep its parser workaround in memory.
class Document
  attr_reader :value, :root

  def initialize(source)
    @source = source.lines
    lines = @source.dup
    @columns = Hash.new { |hash, line| hash[line] = [] }
    begin
      stream = Psych.parse_stream(lines.join)
    rescue Psych::SyntaxError => error
      raise unless error.problem == "found unexpected ':'"
      line, column = error.line - 1, error.column - 1
      token = lines.fetch(line)[column..-1][/\A[a-z][a-z0-9+.-]*:\/\/[^\s,\[\]{}]+/i]
      raise unless token
      quoted = "'#{token.gsub("'", "''")}'"
      @columns[line] << [column, column + quoted.length, quoted.length - token.length]
      lines[line] = lines[line].dup
      lines[line][column, token.length] = quoted
      retry
    end
    require_config(stream.children.size <= 1, 'Clash YAML 包含多个文档')
    @root = stream.children.first&.root
    @root = nil if @root.is_a?(Psych::Nodes::Scalar) && @root.plain && @root.value.empty?
    @value = mapping(Psych.safe_load(lines.join, permitted_classes: [Date, Time, Symbol], aliases: true))
  end

  def field(node, name, ignore_case: false)
    require_config(node.is_a?(Psych::Nodes::Mapping), 'Clash 配置使用了无法安全编辑的 YAML 结构')
    matches = node.children.each_slice(2).select do |key, _|
      key.is_a?(Psych::Nodes::Scalar) && (ignore_case ? key.value.downcase : key.value) == name
    end
    require_config(matches.size < 2, 'Clash YAML 含有重复字段')
    matches.first&.last
  end

  def offset(line, column)
    # Only parser-inserted quotes affect source coordinates.
    @columns[line].reverse_each do |first, last, added|
      require_config(column <= first || column >= last, '无法定位 Clash YAML 编辑位置')
      column -= added if column >= last
    end
    @source.first(line).sum(&:length) + column
  end

  def put(node, name, value, ignore_case: false)
    if (old = field(node, name, ignore_case: ignore_case))
      first = offset(old.start_line, old.start_column)
      last = offset(old.end_line, old.end_column)
      require_config(old.is_a?(Psych::Nodes::Scalar), '无法安全替换 Clash 扩展字段')
      return [first, last, " #{JSON.generate(value)}"]
    end
    add(node, "#{JSON.generate(name)}: #{JSON.generate(value)}")
  end

  # Insert between items so comments, indentation and trailing flow commas survive.
  def insert_items(node, before, after)
    index = before.each_index.find { |i| before[i] != after[i] } || before.size
    count = after.size - before.size
    require_config(count > 0 && after.drop(index + count) == before.drop(index), '无法安全增补 Clash 列表')
    items = after.slice(index, count).map { |item| JSON.generate(item) }
    if node.style == Psych::Nodes::Sequence::FLOW
      if index.zero?
        pos = offset(node.start_line, node.start_column) + 1
        text = items.join(', ') + (before.empty? ? '' : ', ')
      else
        previous = node.children.fetch(index - 1)
        pos = offset(previous.end_line, previous.end_column)
        text = ', ' + items.join(', ')
      end
    else
      line = index.zero? ? node.start_line : (node.children[index]&.start_line || node.end_line)
      pos = offset(line, 0)
      text = items.map { |item| "#{' ' * node.start_column}- #{item}\n" }.join
      text = "\n" + text if line > 0 && !@source[line - 1].end_with?("\n")
    end
    [pos, pos, text]
  end

  def add(node, yaml)
    require_config(node.is_a?(Psych::Nodes::Mapping) || node.is_a?(Psych::Nodes::Sequence),
                   'Clash 配置使用了无法安全编辑的 YAML 结构')
    first = offset(node.start_line, node.start_column)
    if node.style == Psych::Nodes::Mapping::FLOW
      first += 1
      [first, first, yaml + (node.children.empty? ? '' : ', ')]
    else
      yaml = "- #{yaml}" if node.is_a?(Psych::Nodes::Sequence)
      [first, first, yaml + "\n" + (' ' * node.start_column)]
    end
  end

  def edit(*changes)
    source = @source.join
    changes.sort_by(&:first).reverse_each { |from, to, value| source[from...to] = value }
    source
  end
end

def normalized(map)
  map.transform_keys { |key| key.is_a?(String) ? key.downcase(:ascii) : key }
end

def combine(base, overlay, root: true)
  base.merge(overlay) do |key, old, new|
    if old.is_a?(Hash) && new.is_a?(Hash) && (!root || key != 'hosts')
      root && key == 'dns' ? old.merge(new) : combine(old, new, root: false)
    else
      new
    end
  end
end

def apply_sequence(base, extension)
  removed = sequence(extension['delete'])
  sequence(extension['prepend']) + sequence(base).reject do |item|
    removed.include?(item.is_a?(Hash) ? item['name'] : item)
  end + sequence(extension['append'])
end

def profile_file(item)
  file = item['file']
  require_config(file.is_a?(String) && file.match?(/\A[[:alnum:]_. -]+\.[a-z0-9]+\z/i),
                 'Clash 扩展文件名不受支持')
  "profiles/#{file}"
end

def port_in?(value, port)
  value.to_s.split(',').any? do |range|
    match = /\A\s*(\d+)\s*(?:-\s*(\d+)\s*)?\z/.match(range)
    require_config(match, 'Clash 监听端口格式不受支持')
    (match[1].to_i..(match[2] || match[1]).to_i).cover?(port)
  end
end

def same_filename?(left, right)
  left.is_a?(String) && left.unicode_normalize(:nfd).casecmp?(right.unicode_normalize(:nfd))
end

SEQUENCES = {'rules' => 'rules', 'proxies' => 'proxies', 'proxy-groups' => 'groups'}.freeze

def update_fields(source, changes)
  original = normalized(Document.new(source).value)
  changes.each do |key, value|
    doc = Document.new(source)
    old = doc.root && doc.field(doc.root, key, ignore_case: true)
    next if old && original[key] == value
    source = if old.is_a?(Psych::Nodes::Sequence)
      doc.edit(doc.insert_items(old, original[key], value))
    elsif doc.root
      doc.edit(doc.put(doc.root, key, value, ignore_case: true))
    else
      source.empty? ? "#{key}: #{JSON.generate(value)}\n" : "#{source.chomp}\n#{key}: #{JSON.generate(value)}\n"
    end
  end
  require_config(normalized(Document.new(source).value) == original.merge(changes), '无法安全编辑 Clash 扩展')
  source
end

def build_plan(root, stage, port, group, vm: nil, options_only: false, host_policy: nil, overrides: nil, snapshots: {})

  read = lambda do |relative, required = false|
    next overrides[relative] if overrides && overrides.key?(relative)
    begin
      data = File.open(File.join(root, relative), File::RDONLY | File::NOFOLLOW | File::NONBLOCK) do |file|
        info = file.stat
        require_config(info.file? && info.nlink == 1 && info.uid == Process.uid, 'Clash 文件类型或归属异常')
        data = file.read(16 * 1024 * 1024 + 1) || ''
        require_config(data.bytesize <= 16 * 1024 * 1024, 'Clash 配置文件过大')
        data.force_encoding(Encoding::UTF_8)
      end
    rescue Errno::ENOENT
      require_config(!required, 'Clash 订阅或扩展文件缺失')
    end
    digest = data && Digest::SHA256.hexdigest(data)
    require_config(!snapshots.key?(relative) || snapshots[relative] == digest, 'Clash 文件在预览期间改变')
    snapshots[relative] = digest
    data
  end

  profiles = Document.new(read.call('profiles.yaml', true))
  items = sequence(profiles.value['items']).map { |item| mapping(item) }
  by_uid = items.map { |item| [item['uid'], item] }.to_h
  require_config(by_uid.size == items.size && !by_uid.key?(nil), 'Clash profile 标识重复或缺失')
  uid = profiles.value['current']
  current = by_uid[uid]
  require_config(current && %w[remote local].include?(current['type']), '请先在 Clash Verge 选择已导入的订阅')
  option = mapping(current['option'])
  base = normalized(Document.new(read.call(profile_file(current), true)).value)

  extension = lambda do |type, id|
    entry = by_uid[id]
    next '' if entry.nil? && id == type.capitalize
    require_config(entry && entry['type'] == type, 'Clash 订阅扩展引用无效')
    read.call(profile_file(entry), true)
  end
  scripts = ['Script', option['script']].compact.uniq.map { |id| extension.call('script', id) }
  custom = scripts.any? do |script|
    identity = script.gsub(/\r\n?|[\u2028\u2029]/, "\n").lines.reject { |line| line.lstrip.start_with?('//') }.join.strip
    !identity.empty? && !identity.match?(/\Afunction\s+main\s*\(\s*config\s*,\s*profileName\s*\)\s*\{\s*return[ \t]+config\s*;\s*\}\z/)
  end
  require_config(!custom || options_only || host_policy, '当前订阅使用自定义覆写脚本，无法安全自动写入。请手动配置后重载，或切回无脚本的订阅')
  raw = {}
  extensions = {}
  SEQUENCES.each do |field, type|
    raw[type] = extension.call(type, option[type] || type.capitalize)
    ext = extensions[type] = Document.new(raw[type]).value
    if type == 'proxies' && !ext.empty?
      deleted = sequence(ext['delete'])
      groups = sequence(base['proxy-groups']).map do |entry|
        entry['proxies'].is_a?(Array) ? entry.merge('proxies' => entry['proxies'] - deleted) : entry.dup
      end
      added = (sequence(ext['prepend']) + sequence(ext['append'])).map { |row| row.is_a?(Hash) ? row['name'] : row }.compact
      first = groups.find { |row| %w[select selector].include?(row['type'].to_s.downcase) }
      first['proxies'] = (added + sequence(first['proxies'])).uniq if first && !added.empty?
      base['proxy-groups'] = groups
    end
    base[field] = apply_sequence(base[field], ext) unless ext.empty?
  end

  merge_id = option['merge'] || 'Merge'
  global = normalized(Document.new(extension.call('merge', 'Merge')).value)
  raw['merge'] = merge_id == 'Merge' ? '' : extension.call('merge', merge_id)
  overlay = normalized(Document.new(raw['merge']).value)
  settings = Document.new(read.call('config.yaml', true)).value
  verge = Document.new(read.call('verge.yaml') || '').value
  # Clash Verge Rev applies sequences, app settings, global merge, then profile merge.
  candidate = combine(combine(base.merge(settings), global), overlay)
  ports = %w[mixed-port port socks-port redir-port tproxy-port]
  ports.each { |key| candidate[key] = settings[key] if settings.key?(key) }
  tun = mapping(candidate['tun']).merge(mapping(settings['tun']))
  candidate['tun'] = tun.merge('enable' => verge['enable_tun_mode'] == true) unless tun.empty?
  dns_setting = mapping(mapping(verge['profile_dns_settings'])[uid])['enabled']
  if dns_setting.nil? ? verge['enable_dns_settings'] : dns_setting
    dns = Document.new(read.call('dns_config.yaml') || '').value
    candidate['hosts'] = dns['hosts'] if dns['hosts'].is_a?(Hash) && !dns['hosts'].empty?
    values = mapping(dns.fetch('dns') { dns.reject { |key, _| key == 'hosts' } })
    candidate['dns'] = mapping(candidate['dns']).merge(values.reject { |_, value| value.nil? || value == false || (value.respond_to?(:empty?) && value.empty?) })
  end

  shared_extension = lambda do |type, id|
    id == type.capitalize || items.any? do |other|
      other['uid'] != uid && other['uid'] != id &&
        (mapping(other['option'])[type] == id || same_filename?(other['file'], by_uid.fetch(id)['file']))
    end
  end
  inherited = !sequence(candidate['listeners']).empty? &&
    (!overlay.key?('listeners') || shared_extension.call('merge', merge_id))
  compatible = false
  if custom && host_policy
    rules = HostRules.apply(scripts, candidate, host_policy)
    require_config(rules || options_only, '当前订阅使用无法安全验证的自定义覆写脚本，请手动接入')
    if rules
      candidate['rules'] = rules
      compatible = true
      unless overrides
        generated = Document.new(read.call('clash-verge.yaml') || '').value
        aligned = %w[proxies proxy-groups listeners rules].all? do |key|
          sequence(candidate[key]) == sequence(generated[key])
        end
      end
    end
  end
  if options_only
    keys = %w[rules proxy-groups proxies proxy-providers mixed-port port socks-port redir-port tproxy-port
              external-controller external-controller-tls dns listeners]
    return JSON.generate(active: Digest::SHA256.hexdigest(uid), snapshots: snapshots,
                         custom: custom, compatible: compatible, aligned: aligned, inherited: inherited,
                         candidate: bounded_tree(candidate.select { |k, _| keys.include?(k) }))
  end
  if vm
    rules_masked = [settings, global, overlay].any? { |layer| layer.key?('rules') }
    changes, vm_result = vm.call(candidate, uid, rules_masked ? nil : sequence(extensions['rules']['prepend']))
  else
    groups = sequence(candidate['proxy-groups']).map { |row| mapping(row)['name'] }
    require_config(groups.count(group) == 1, '找不到唯一的指定代理组，请核对当前订阅中的组名')
    endpoints = %w[external-controller external-controller-tls].map { |key| candidate[key] }
    endpoints << mapping(candidate['dns'])['listen'] if mapping(candidate['dns'])['enable']
    require_config(!ports.any? { |key| port_in?(candidate[key], port) } &&
                   !endpoints.compact.any? { |addr| addr.to_s.end_with?(":#{port}") }, '专用端口与现有 Clash 端口冲突')
    listeners = sequence(candidate['listeners']).map { |row| mapping(row) }
    conflicts = listeners.select { |row| port_in?(row['port'], port) }
    matches = conflicts.size == 1 && conflicts.first.values_at('listen', 'proxy') == ['127.0.0.1', group] &&
      %w[http mixed].include?(conflicts.first['type']) && conflicts.first['port'].to_s == port.to_s
    require_config(matches || conflicts.empty?, '专用端口与已有监听器冲突')
    listener = {'name' => "asvm-local-#{port}", 'type' => 'mixed', 'listen' => '127.0.0.1', 'port' => port, 'proxy' => group}
    require_config(matches || listeners.none? { |row| row['name'] == listener['name'] },
                   '专用监听器名称与已有监听器冲突')
    changes = matches ? {} : {'listeners' => [listener] + listeners}
  end

  if overrides
    require_config(changes.empty?, '扩展没有按预期生效，请检查当前订阅和覆写顺序')
    return [candidate, vm_result]
  end

  files = []
  cloned = false
  new_list = false
  unless changes.empty?
    require_config(!compatible || aligned, '脚本生成结果与当前订阅不一致，请重载后重试或手动接入')
    registry = profiles
    changes.each do |field, rows|
      type = SEQUENCES[field] || 'merge'
      id = option[type] || type.capitalize
      entry = by_uid[id]
      if type == 'merge'
        require_config(!inherited, '监听来自订阅、全局配置或共享扩展，自动覆盖会阻断更新。请在原来源手动添加专用监听并重载后重试')
        new_list = !overlay.key?('listeners')
        edits = {'listeners' => rows}
      else
        require_config([settings, global, overlay].none? { |layer| layer.key?(field) },
                       '已有设置或合并扩展整表覆盖了节点、组或规则。请备份并在原处核对或恢复扩展，再重载重试')
        ext = extensions[type]
        require_config((ext.keys - %w[prepend append delete]).none? { |key| %w[prepend append delete].include?(key.to_s.downcase) },
                       '序列扩展字段大小写异常，请核对原扩展')
        edits = %w[prepend append delete].map { |key| [key, sequence(ext[key])] }.to_h
        if type == 'rules'
          existing = edits['prepend']
          common = rows.each_index.find { |i| rows[i] != existing[i] } || rows.size
          # A policy upgrade may insert a rule before an unchanged suffix.
          # Keep that suffix in place so its YAML comments and order survive.
          if host_policy && rows == host_policy && common < rows.size
            tail = rows.drop(common + 1)
            common += tail.size if existing.drop(common).take(tail.size) == tail
          end
          edits['prepend'] = rows + existing.drop(common)
        else
          edits['append'] += rows
        end
      end
      shared = shared_extension.call(type, id)
      require_config(!entry || !same_filename?(current['file'], entry['file']), '扩展与订阅共用文件，无法安全编辑')
      if shared
        require_config(type != 'merge' || (overlay.keys & SEQUENCES.keys).empty?,
                       '共享合并扩展包含整表覆盖，无法安全复制。请先备份并手动恢复订阅扩展')
        cloned ||= !raw[type].empty?
        new_id = "#{type[0]}-asvm-#{Digest::SHA256.hexdigest(uid)[0, 16]}"
        file = "#{new_id}.yaml"
        relative = "profiles/#{file}"
        require_config(!by_uid.key?(new_id) && items.none? { |item| same_filename?(item['file'], file) } &&
                       read.call(relative).nil?, '专用扩展名称已存在，请核对上次写入与备份')
        list = registry.field(registry.root, 'items')
        registered = registry.value['items']
        index = registered.index { |item| item['uid'] == uid }
        active = list.children.fetch(index)
        options = registry.field(active, 'option')
        updated_option = mapping(registered[index]['option']).merge(type => new_id)
        reference = if options.is_a?(Psych::Nodes::Mapping)
          registry.put(options, type, new_id)
        else
          registry.put(active, 'option', updated_option)
        end
        added = {'uid' => new_id, 'type' => type, 'file' => file}
        updated = Document.new(registry.edit(reference, registry.add(list, JSON.generate(added))))
        expected = registered.dup
        expected[index] = registered[index].merge('option' => updated_option)
        require_config(updated.value == registry.value.merge('items' => [added] + expected), '无法安全编辑 Clash profile 索引')
        registry = updated
      else
        relative = profile_file(entry)
      end
      files << [relative, update_fields(raw[type], edits)]
    end
    files << ['profiles.yaml', registry.edit] unless registry.equal?(profiles)
    # Re-read our proposed files in Verge order, including the implicit first selector update.
    candidate, checked = build_plan(root, nil, port, group, vm: vm, host_policy: host_policy,
                                    overrides: files.to_h, snapshots: snapshots)
    if vm
      require_config(checked.values_at(:chain, :port) == vm_result.values_at(:chain, :port),
                     '扩展改变了专用链路，请核对首跳和监听')
    end
    files.each do |path, contents|
      dest = File.join(stage, 'output', path)
      FileUtils.mkdir_p(File.dirname(dest), mode: 0700)
      File.write(dest, contents, perm: 0600)
    end
    vm_result[:script_rules] = candidate['rules'] if compatible
    paths = %w[proxy-providers rule-providers].flat_map do |key|
      mapping(candidate[key]).values.map { |provider| mapping(provider)['path'] }.compact
    end
    File.write(File.join(stage, 'candidate.yaml'), YAML.dump(candidate), perm: 0600)
  end
  result = {files: files.map(&:first), snapshots: snapshots, new_listener_list: new_list, cloned: cloned, providers: paths || []}
  JSON.generate(result.merge(vm_result || {}))
end

def run_merge
  puts yield
rescue ConfigError => error
  abort "ASVM: #{error.message}"
rescue Psych::SyntaxError => error
  abort "ASVM: Clash YAML 第 #{error.line} 行无法解析"
rescue Psych::Exception, SystemCallError, TypeError, ArgumentError, NoMethodError, IndexError
  abort 'ASVM: 无法安全构建 Clash 候选，请检查订阅和扩展格式'
end

if $PROGRAM_NAME == __FILE__
  root, stage, local_port, group = ARGV
  run_merge { build_plan(root, stage, Integer(local_port, 10), group) }
end
