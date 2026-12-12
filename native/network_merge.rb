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
      # A block value can end at the start of the following line.
      replacement = " #{JSON.generate(value)}"
      if old.end_line > old.start_line
        first = offset(old.start_line, 0)
        replacement = (' ' * old.start_column) + JSON.generate(value) + "\n"
      end
      return [first, last, replacement]
    end
    add(node, "#{JSON.generate(name)}: #{JSON.generate(value)}")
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

def build_plan(root, stage, port, group, vm: nil)
  snapshots = {}

  read = lambda do |relative, required = false|
    begin
      data = File.open(File.join(root, relative), File::RDONLY | File::NOFOLLOW | File::NONBLOCK) do |file|
        info = file.stat
        require_config(info.file? && info.nlink == 1 && info.uid == Process.uid, 'Clash 文件类型或归属异常')
        data = file.read(16 * 1024 * 1024 + 1)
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
  %w[rules proxies groups].zip(%w[rules proxies proxy-groups]).each do |type, field|
    ext = Document.new(extension.call(type, option[type] || type.capitalize)).value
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

  ['Script', option['script']].compact.uniq.each do |id|
    script = extension.call('script', id)
    identity = script.lines.reject { |line| line.lstrip.start_with?('//') }.join.gsub(/\s+/, '')
    require_config(identity.empty? || identity == 'functionmain(config,profileName){returnconfig;}',
                   '当前订阅使用自定义覆写脚本，请在 Clash Verge 手动添加并确认监听')
  end
  merge_id = option['merge'] || 'Merge'
  global = normalized(Document.new(extension.call('merge', 'Merge')).value)
  raw_overlay = extension.call('merge', merge_id)
  overlay = Document.new(raw_overlay)
  settings = Document.new(read.call('config.yaml', true)).value
  verge = Document.new(read.call('verge.yaml') || '').value
  # Clash Verge Rev applies sequences, app settings, global merge, then profile merge.
  candidate = combine(combine(base.merge(settings), global), normalized(overlay.value))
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

  if vm
    changes, vm_result = vm.call(candidate, uid)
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

  files = []
  inherited = false
  cloned = false
  unless changes.empty?
    entry = by_uid[merge_id]
    shared = merge_id == 'Merge' || items.any? do |other|
      other['uid'] != uid && other['uid'] != merge_id &&
        (mapping(other['option'])['merge'] == merge_id || same_filename?(other['file'], entry['file']))
    end
    require_config(merge_id == 'Merge' || !same_filename?(current['file'], entry['file']),
                   '合并扩展与订阅共用文件，无法安全编辑')
    if shared
      cloned = merge_id != 'Merge'
      id = "m-asvm-#{Digest::SHA256.hexdigest(uid)[0, 16]}"
      file = "#{id}.yaml"
      relative = "profiles/#{file}"
      require_config(!by_uid.key?(id) && items.none? { |item| same_filename?(item['file'], file) } &&
                     read.call(relative).nil?, '专用合并扩展名称已存在')
      raw_overlay = '' if merge_id == 'Merge' # The global overlay already applies before this one.
      overlay = Document.new(raw_overlay)
      list = profiles.field(profiles.root, 'items')
      active = list.children.fetch(items.index(current))
      options = profiles.field(active, 'option')
      reference = if options.is_a?(Psych::Nodes::Mapping)
        profiles.put(options, 'merge', id)
      else
        profiles.put(active, 'option', option.merge('merge' => id))
      end
      registry = profiles.edit(reference, profiles.add(list, JSON.generate({'uid' => id, 'type' => 'merge', 'file' => file})))
      expected_items = [{'uid' => id, 'type' => 'merge', 'file' => file}] + items.map do |item|
        item == current ? item.merge('option' => option.merge('merge' => id)) : item
      end
      require_config(Document.new(registry).value == profiles.value.merge('items' => expected_items), '无法安全编辑 Clash profile 索引')
    else
      relative = profile_file(entry)
    end
    updated = raw_overlay
    changes.each do |name, values|
      document = Document.new(updated)
      old_list = document.root && document.field(document.root, name, ignore_case: true)
      inherited ||= !old_list && !sequence(candidate[name]).empty?
      updated = if old_list.is_a?(Psych::Nodes::Sequence) && values.drop(1) == candidate[name]
        document.edit(document.add(old_list, JSON.generate(values.first)))
      elsif document.root.is_a?(Psych::Nodes::Mapping)
        document.edit(document.put(document.root, name, values, ignore_case: true))
      else
        require_config(document.value.empty?, '合并扩展 YAML 无法安全编辑')
        "#{updated.empty? ? '' : updated.chomp + "\n"}#{name}: #{JSON.generate(values)}\n"
      end
      candidate[name] = values
    end
    require_config(normalized(Document.new(updated).value) == normalized(overlay.value).merge(changes),
                   '无法安全编辑 Clash 合并扩展')
    files << [relative, updated]
    files << ['profiles.yaml', registry] if registry
    files.each do |path, contents|
      dest = File.join(stage, 'output', path)
      FileUtils.mkdir_p(File.dirname(dest), mode: 0700)
      File.write(dest, contents, perm: 0600)
    end
    paths = %w[proxy-providers rule-providers].flat_map do |key|
      mapping(candidate[key]).values.map { |provider| mapping(provider)['path'] }.compact
    end
    File.write(File.join(stage, 'candidate.yaml'), YAML.dump(candidate), perm: 0600)
  end
  result = {files: files.map(&:first), snapshots: snapshots, inherited: inherited, cloned: cloned, providers: paths || []}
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
